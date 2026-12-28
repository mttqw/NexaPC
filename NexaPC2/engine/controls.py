"""Logical controls shared with the existing game controllers. No native child windows."""
import base64
import ctypes
import itertools
import os
from functools import lru_cache
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps

# TOKENS

GUTTER = 0
PADX = 19
PADY = (16,14)
ids = itertools.count(1)
window = None

from language import tr
class Dialogs:
    def __getattr__(self, key):
        def open_dialog(title="", message="", *, parent=None, **options):
            title,message=tr(title),tr(message)
            if key.startswith("show") or key == "askyesno":
                flags = {"askyesno":0x124, "showinfo":0x40, "showwarning":0x30}[key]
                return ctypes.windll.user32.MessageBoxW(window, str(message),title, flags) == 6
            # Only use the Windows file dialogs. The Slint window owns all application UI.
            from tkinter import filedialog as native
            import tkinter as tk
            root = tk.Tk()
            root.withdraw()
            try:
                root.attributes("-topmost",True)
                return getattr(native,key)(parent=root,title=title,**options)
            finally:
                root.destroy()
        return open_dialog
messagebox = filedialog = Dialogs()

class BooleanVar:
    def __init__(self, master=None, value=False):
        self.value = bool(value)
    def get(self): return self.value
    def set(self, value): self.value = bool(value)

def font(style="body", bold=False):
    return (SIZES[style], bold or style in ("title","number","page"))

def icon(name, color=TEXT, size=19):
    return (name,size,size)

def picture(image,w,h,light=None):
    def encode(im):
        return base64.b64encode(im.convert("RGBA").resize((w*2,h*2)).tobytes()).decode()
    return ("",w,h,encode(image),encode(light) if light else None)

def thumbnail(image):
    img = ImageOps.fit(image.convert("RGBA"),(110,88))
    alpha = Image.new("L",img.size)
    ImageDraw.Draw(alpha).rounded_rectangle((0,0,109,87),14,fill=255)
    img.putalpha(alpha)
    return picture(img,55,44)

def pair(pad):
    return pad if isinstance(pad,tuple) else (pad,pad)

@lru_cache(32)
def face(size,bold):
    name = "seguisb.ttf" if bold else "segoeui.ttf"
    return ImageFont.truetype(str(Path(os.environ["SystemRoot"])/"Fonts"/name),size)
@lru_cache(4096)
def measure(text,size,bold):
    return int(face(size,bold).getlength(text))+3 if text else 0

class Node:
    def __init__(self,master,kind,**opts):
        self.id = next(ids)
        self.app = master.app
        self.kind = kind
        self.opts = opts
        self.children = []
        self.columns = {}
        self.uniform = set()
        self.slot = {}
        self.visible = False
        self.events = {}
        self.value = str(next(iter(opts.get("values",[])),""))
        self.after_idle = self.app.after_idle
        master.children.append(self)

    def grid(self,**slot):
        self.slot.update(slot)
        self.visible = True
    grid_configure = grid
    def grid_remove(self): self.visible = False
    def grid_info(self): return self.slot if self.visible else {}
    def grid_columnconfigure(self,index,weight=0,uniform=None,**opts):
        self.columns[index] = weight
        if uniform: self.uniform.add(index)
    def cget(self,name): return self.opts.get(name)
    def configure(self,**opts): self.opts.update(opts)
    def bind(self,event,fn,**kw): self.events[event] = fn
    def get(self,*args): return self.value
    def set(self,value): self.value = value
    def delete(self,*args): self.value = ""
    def insert(self,index,text): self.value = str(text)
    def toggle(self):
        if self.cget("state") == "disabled": return
        var = self.opts["variable"]
        var.set(not var.get())
        if self.cget("command"): self.cget("command")()

    def interact(self,value):
        if self.cget("state") == "disabled": return
        if self.kind=="combo" and not self.opts.get("catalog"):
            value=next((v for v in self.opts["values"] if tr(v)==value),value)
        cmd = self.cget("command")
        if self.kind == "check":
            self.toggle()
        elif self.kind == "combo" and value in self.opts["values"]:
            self.value = value
            if cmd: cmd(value)
        elif self.kind in ("edit","multi"):
            self.value = value
            if "<KeyRelease>" in self.events: self.events["<KeyRelease>"](None)
        elif cmd: cmd()
        elif "<Button-1>" in self.events: self.events["<Button-1>"](None)

    def measure(self):
        o = self.opts
        self.w,self.h = o.get("width",1),o.get("height",1)
        s = self.slot
        self.col,self.row = s.get("column",0),s.get("row",0)
        self.cols,self.rows = s.get("columnspan",1),s.get("rowspan",1)
        self.l,self.r = pair(s.get("padx",0))
        self.t,self.b = pair(s.get("pady",0))
        self.sticky = s.get("sticky","")
        self.items = [v for v in self.children if v.visible]
        if self.kind == "frame":
            for item in self.items: item.measure()
            self.widths = [0]*max([1]+[v.col+v.cols for v in self.items]+[i+1 for i in self.columns])
            for item in sorted(self.items,key=lambda v:v.cols):
                self.expand(self.widths,item.col,item.cols,item.w+item.l+item.r,self.columns)
            if self.uniform:
                largest = max(self.widths[i] for i in self.uniform)
                for i in self.uniform: self.widths[i] = largest
            self.w = max(self.w,sum(self.widths))
        if self.kind in ("label","button","check"):
            size,bold = o.get("font",font())
            natural = max([measure(line,size,bold) for line in tr(str(o.get("text",""))).splitlines()] or [0])
            if o.get("wraplength"): natural = min(natural,o["wraplength"])
            if o.get("image"):
                natural += o["image"][1] + (7 if o.get("text") else 0)
                self.h = max(self.h,o["image"][2])
            if self.kind == "button": natural += 20
            if self.kind == "check" and natural: natural += 28
            self.w = max(self.w,natural)

    @staticmethod
    def expand(values,start,count,need,weights):
        span = range(start,start+count)
        diff = need-sum(values[i] for i in span)
        if diff <= 0: return
        total = sum(weights.get(i,0) for i in span)
        for i in span:
            values[i] += diff*(weights.get(i,0)/total if total else 1/count)

    def layout(self,width):
        self.aw = width
        if self.kind == "label" and self.opts.get("text"):
            size,bold = self.opts.get("font",font())
            limit = max(10,min(width,self.opts.get("wraplength",width)))
            lines = 0
            for line in tr(str(self.opts["text"])).splitlines():
                lines += 1
                if measure(line,size,bold) <= limit+1: continue
                current = ""
                for word in line.split():
                    trial = (current+" "+word).lstrip()
                    if current and measure(trial,size,bold)>limit-2:
                        lines += 1
                        current = word
                    else: current = trial
            self.h = max(self.h,lines*(size+5)+2)
        if not self.items: return
        ws = self.widths
        flex = [i for i,w in self.columns.items() if w]
        if self.uniform:
            available = width-sum(w for i,w in enumerate(ws) if i not in self.uniform)
            for i in self.uniform: ws[i] = available/len(self.uniform)
        elif sum(ws)>width:
            for group in (flex,range(len(ws))):
                deficit=sum(ws)-width
                if deficit <= 0: break
                total=sum(max(0,ws[i]-35) for i in group)
                if total:
                    for i in group: ws[i]-=max(0,ws[i]-35)*min(1,deficit/total)
        elif flex:
            self.expand(ws,0,len(ws),width,self.columns)
        hs = [0]*max(v.row+v.rows for v in self.items)
        for v in sorted(self.items,key=lambda v:v.rows):
            space=max(1,sum(ws[v.col:v.col+v.cols])-v.l-v.r)
            actual=space if "w" in v.sticky and "e" in v.sticky else min(space,v.w)
            v.x=sum(ws[:v.col])+v.l+(0 if "w" in v.sticky else (space-actual)*(1 if "e" in v.sticky else .5))
            v.layout(actual)
            self.expand(hs,v.row,v.rows,v.h+v.t+v.b,{})
        for v in self.items:
            gap=sum(hs[v.row:v.row+v.rows])-v.t-v.b-v.h
            v.y=sum(hs[:v.row])+v.t+(0 if "n" in v.sticky else gap*(1 if "s" in v.sticky else .5))
        self.h = max(self.h,sum(hs))

    def draw(self,x,y,items,actions,dark):
        def ink(c):
            return c[int(dark)] if isinstance(c,tuple) else c or ""
        o = self.opts
        interactive = self.kind in ("button","check","edit","multi","combo") or "<Button-1>" in self.events
        if interactive: actions[self.id] = self
        if self.kind != "frame" or o.get("fg_color") or o.get("border_width") or interactive:
            img = o.get("image") or ("",0,0)
            size,bold = o.get("font",font())
            items.append(dict(id=self.id,kind=self.kind,x=round(x),y=round(y),w=round(self.aw),h=round(self.h),
                text=str(self.value) if self.kind in ("edit","multi") else tr(str(self.value if self.kind=="combo" else o.get("text",""))),
                hint=tr(o.get("hint","")),size=size,bold=bool(bold),center=o.get("anchor")=="center",
                bg=ink(o.get("fg_color")),ink=ink(o.get("text_color",TEXT)),
                line=ink(o.get("border_color",EDGE)),radius=o.get("corner_radius",0),
                border=o.get("border_width",0),icon=img[0],iw=img[1],ih=img[2],
                pixels=(img[4] if not dark and img[4] else img[3]) if len(img)>3 else "",
                checked=bool(o.get("variable") and o["variable"].get()),
                progress=self.value if self.kind=="progress" else 0,fill=ink(o.get("progress_color")),
                enabled=o.get("state")!="disabled",interactive=interactive,choices=[o["catalog"]] if "catalog" in o else [tr(v) for v in o.get("values",[])]))
        for v in self.items: v.draw(x+v.x,y+v.y,items,actions,dark)

def frame(master,**kw): return Node(master,"frame",**kw)
def label(master,text="",style="body",color=TEXT,bold=False,**kw):
    return Node(master,"label",**(dict(text=text,font=font(style,bold),text_color=color,height=22)|kw))
def button(master,text,command,kind="primary",symbol=None,**kw):
    bg,fg,border = {"primary":(PRIMARY,ON_PRIMARY,0),"danger":(DANGER_BG,WHITE,0),
        "quiet":(None,MUTED,0),"outline":(SURFACE,TEXT,1),"soft":(TAG,TEXT,1)}[kind]
    return Node(master,"button",**(dict(text=text,command=command,width=100,height=35,
        font=font(bold=True),fg_color=bg,text_color=fg,corner_radius=10,border_width=border,
        image=icon(symbol,fg,16) if symbol else None)|kw))
def Badge(master,text="",width=0,height=26):
    return label(master,text,"small",bold=True,width=width,height=height,fg_color=TAG,
                 border_color=EDGE,border_width=1,corner_radius=height/2,anchor="center")
def combo(master,values,command=None,width=170,**kw):
    return Node(master,"combo",width=width,height=35,values=list(values),command=command,
                fg_color=SUBTLE,border_width=1,corner_radius=10,**kw)
def entry(master,hint="",width=160,**kw):
    return Node(master,"edit",hint=hint,width=width,height=35,fg_color=SUBTLE,border_width=1,corner_radius=10,**kw)
def textbox(master,**kw):
    return Node(master,"multi",**(dict(border_width=1,corner_radius=10)|kw))
def check(master,variable,command=None,**kw):
    return Node(master,"check",**(dict(variable=variable,command=command,width=18,height=22)|kw))
def switch(master,text,variable,command):
    return check(master,variable,command,text=text,width=195)
def progress(master,color=PRIMARY,height=6):
    v = Node(master,"progress",height=height,width=100,fg_color=BORDER,progress_color=color,corner_radius=height/2)
    v.set(0)
    return v
def rule(master,row,span=1,pad=PADX):
    frame(master,height=1,fg_color=LINE).grid(row=row,column=0,columnspan=span,padx=pad,sticky="ew")

"""Offline heuristics, not measured game benchmarks."""
import json
import re
import theme as t
from modules.windows_startup import run
from .base import Page, clear
from .compare import LABELS, OPTIONS, SLUGS, NAMES, SCORES

# Estimated CPU and GPU ceilings at 1080p, medium, native raster.
# Reference hardware: Ryzen 5 5600 / RTX 4060. Do not infer benchmark precision.
GAMES = {
    "Counter-Strike 2": (245,285), "World of Tanks": (230,265), "Rust": (98,118),
    "Valorant": (355,430), "Fortnite": (180,155), "Dota 2": (175,245),
    "Apex Legends": (200,172), "PUBG": (155,154), "War Thunder": (210,203),
    "Cyberpunk 2077": (120,87), "GTA V Legacy": (145,165),
    "Red Dead Redemption 2": (123,99), "Forza Horizon 5": (155,143),
    "Call of Duty: Warzone": (120,106), "Battlefield 2042": (110,118),
    "Rainbow Six Siege": (275,300), "League of Legends": (235,365),
    "Overwatch 2": (230,215), "The Finals": (112,115),
    "Hogwarts Legacy": (90,82), "Baldur’s Gate 3": (105,123),
    "The Witcher 3": (121,109), "Marvel Rivals": (117,92),
    "Escape from Tarkov": (80,102), "Helldivers 2": (87,79),
}
RES = {"1080p":1, "1440p":.71, "2160p":.39}
ALL = "Все игры"

def estimate(game,cpu,gpu,res):
    if not cpu or not gpu or cpu<3 or gpu<8:
        return None
    c,g=GAMES[game]
    fps=min(c*(cpu/12.56)**.44,g*(gpu/46.33)**.86*RES[res])
    return round(fps*.75),round(fps*1.25)

def model(key,name):
    def norm(s):
        s=re.sub(r"(@.*|\d+-core processor.*|with radeon.*|\(r\)|\(tm\)|\d+th gen )","",s.lower())
        return re.sub("[^a-z0-9]","",s)
    value=norm(name)
    hits=[slug for slug,label in NAMES[key].items() if norm(label)==value]
    return hits[0] if len(hits)==1 else ""

def detect():
    script="""$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
@{cpu=(Get-CimInstance Win32_Processor | Select-Object -First 1).Name
gpu=@(Get-CimInstance Win32_VideoController | Select-Object -ExpandProperty Name)
ram=[math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory/1GB)} | ConvertTo-Json -Compress"""
    data=json.loads(run(r"WindowsPowerShell\v1.0\powershell.exe","-NoProfile","-NonInteractive","-Command",script).stdout.decode("utf-8-sig"))
    gpu=max((model("gpu",n) for n in data["gpu"]),key=lambda s:SCORES["gpu"].get(s) or 0,default="")
    return model("cpu",data["cpu"]),gpu,data["ram"]

class FPSPage(Page):
    def __init__(self,app):
        super().__init__(app)
        self.pc=dict(cpu="",gpu="")
        self.selected_game=ALL
        self.res="1080p"
        self.ram=None

    def opened(self):
        if not self.cards:self.draw()

    def choose(self,key,name):
        if key in LABELS:
            self.pc[key]=SLUGS[key][name]
        elif key=="res": self.res=name
        else: self.selected_game=name
        self.draw()

    def scan(self):
        if not self.app.isolated:
            self.app.job("detect","Определяем комплектующие…",detect,self.detected)

    def detected(self,result):
        cpu,gpu,self.ram=result
        self.pc.update(cpu=cpu,gpu=gpu)
        self.draw()
        if not cpu or not gpu:self.app.note("Уточните модель вручную.")

    def draw(self):
        clear(self.content)
        self.cards=0
        card,head=self.card("Мой компьютер","monitor")
        t.button(head,"Определить на этом ПК",self.scan,width=190).grid(row=0,column=2)
        row=self.row(card,1)
        for i,key in enumerate(LABELS):
            row.grid_columnconfigure(i,weight=1,uniform="pc")
            pad=(0,8) if not i else (8,0)
            t.label(row,LABELS[key],"small",t.MUTED).grid(row=0,column=i,sticky="w",padx=pad)
            box=t.combo(row,OPTIONS[key],lambda v,k=key:self.choose(k,v),catalog=key)
            box.set(NAMES[key].get(self.pc[key],"Выберите процессор…" if not i else "Выберите видеокарту…"))
            box.grid(row=1,column=i,sticky="ew",padx=pad)
        hint="Определение читает модели ЦП, видеокарты и объём ОЗУ только на этом ПК."
        if self.ram is not None: hint=f"RAM   {self.ram} GB"
        t.label(self.row(card,2),hint,"small",t.MUTED).grid(row=0,column=0,sticky="w")
        card,head=self.card("Прогноз FPS","pulse")
        for i,(key,values,current,width) in enumerate([("game",[ALL,*GAMES],self.selected_game,225),("res",list(RES),self.res,104)]):
            box=t.combo(head,values,lambda v,k=key:self.choose(k,v),width=width)
            box.set(current)
            box.grid(row=0,column=i+2,padx=4)
        desc="Средние настройки, без RT и апскейла. Грубая оценка по баллам ЦП и GPU, не замер."
        t.label(self.row(card,1),desc,"small",t.MUTED).grid(row=0,column=0,sticky="w")
        scores=[SCORES[k].get(v) for k,v in self.pc.items()]
        if not all(self.pc.values()) or not estimate(self.selected_game if self.selected_game!=ALL else "Rust",*scores,self.res):
            msg="Выберите оба компонента для расчёта." if not all(self.pc.values()) else "Недостаточно данных для этой сборки."
            t.label(self.row(card,2),msg).grid(row=0,column=0,sticky="w")
            return
        for i,name in enumerate(GAMES if self.selected_game==ALL else [self.selected_game]):
            low,high=estimate(name,*scores,self.res)
            row=self.row(card,i+2,(0,12))
            t.label(row,name,width=235).grid(row=0,column=0,sticky="w")
            row.grid_columnconfigure(1,weight=2)
            gauge=t.progress(row,t.PRIMARY,height=4)
            gauge.set(min(1,(low+high)/720))
            gauge.grid(row=0,column=1,sticky="ew",padx=18)
            t.label(row,f"{low} – {high} FPS",bold=True,width=123,anchor="e").grid(row=0,column=2,sticky="e")

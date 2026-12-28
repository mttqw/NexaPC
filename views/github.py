"""Local GitHub bookmarks and a curated PC tools shelf."""
import os
import re
import theme as t
from .base import Page, clear, short

TOOLS = (
    ("ShyVortex/dlss-unlocked", "DLSS Unlocked для видеокарт NVIDIA RTX", "monitor"),
    ("GameTechDev/PresentMon", "Время кадра и задержки в играх", "pulse"),
    ("obsproject/obs-studio", "Запись экрана и трансляции", "video"),
    ("microsoft/PowerToys", "Управление окнами и сочетания клавиш", "sliders"),
    ("LibreHardwareMonitor/LibreHardwareMonitor", "Температуры и частоты компонентов ПК", "monitor"),
    ("Rem0o/FanControl.Releases", "Настройка скорости вентиляторов", "boost"),
    ("ShareX/ShareX", "Снимки экрана и быстрые аннотации", "camera"),
    ("CapFrameX/CapFrameX", "Анализ FPS и сравнение игровых сессий", "pulse"),
    ("WinDirStat/windirstat", "Поиск крупных файлов и папок", "ssd"),
)

def repo_name(value):
    if not isinstance(value,str): return ""
    match = re.fullmatch(r"(?:https://github\.com/)?([a-z0-9][a-z0-9-]{0,38})/([a-z0-9_.-]{1,104})/?",
                         value.strip(), re.ASCII | re.I)
    if not match: return ""
    owner, name = match.groups()
    if name.lower().endswith(".git"): name=name[:-4]
    if not name.strip(".") or len(name)>100 or owner.endswith("-"): return ""
    return owner+"/"+name

class GitHubPage(Page):
    def __init__(self, app):
        super().__init__(app)
        saved=app.settings.get("github_repos",[])
        self.pins=[name for v in saved if (name:=repo_name(v))][:50] if isinstance(saved,list) else []
        self.ready=False

    def opened(self):
        if self.ready: return
        card,head=self.card("Мои репозитории","branch")
        bar=self.row(card,1)
        self.entry=t.entry(bar,"Ссылка GitHub или владелец/проект")
        self.entry.grid(row=0,column=0,sticky="ew",padx=(0,10))
        t.button(bar,"Добавить",self.add,symbol="plus",width=124).grid(row=0,column=1)
        self.list=self.row(card,2)
        self.shelf,header=self.card("Подборка проектов","branch")
        self.catalog=self.row(self.shelf,1)
        self.ready=True
        self.refresh()

    def add(self):
        name=repo_name(self.entry.get())
        if not name: return self.app.error("Укажите репозиторий в формате microsoft/PowerToys")
        if name.lower() in {r.lower() for r in self.pins}: return self.app.note("Уже в списке",notify=True)
        if len(self.pins)>=50: return self.app.error("Сохранено 50 ссылок. Сначала уберите одну из них.")
        self.pin(name)

    def pin(self,name):
        remove=name in self.pins
        if not remove and len(self.pins)>=50: return self.app.error("В списке уже 50 ссылок")
        self.pins=[r for r in self.pins if r!=name] if remove else [name]+self.pins
        self.app.persist(github_repos=self.pins)
        self.entry.delete(0,"end")
        self.refresh()
        self.scroll_top()
        self.app.note("Закладка удалена" if remove else "Репозиторий добавлен",notify=True)

    def launch(self,name,tail):
        if self.app.isolated or repo_name(name)!=name: return
        try: os.startfile("https://github.com/"+name+tail)
        except OSError: self.app.error("Не удалось открыть браузер")

    def refresh(self):
        clear(self.list)
        clear(self.catalog)
        if not self.pins:
            t.label(self.list,"Закрепите проект из подборки или добавьте свой по ссылке.",color=t.MUTED).grid(row=0,column=0,sticky="ew")
        for i,name in enumerate(self.pins):
            self.line(self.list,i,name,"github.com/"+name,"branch",True)
        pinned={r.lower() for r in self.pins}
        for i,(name,detail,icon) in enumerate(r for r in TOOLS if r[0].lower() not in pinned):
            self.line(self.catalog,i,name,detail,icon,False)

    def line(self,parent,i,name,detail,icon,pinned):
        if i: t.rule(parent,2*i-1,pad=0)
        row=t.frame(parent)
        row.grid(row=2*i,column=0,sticky="ew",pady=12)
        row.grid_columnconfigure(1,weight=1)
        t.label(row,image=t.icon(icon,t.TEXT,19),width=23).grid(row=0,column=0,padx=(0,12))
        info=t.frame(row)
        info.grid(row=0,column=1,sticky="ew")
        info.grid_columnconfigure(0,weight=1)
        title=name.split("/")[1] if name.split("/")[0].lower()==name.split("/")[1].lower() else short(name,39)
        t.label(info,title,bold=True,height=21).grid(row=0,column=0,sticky="ew")
        t.label(info,short(detail,54),"small",t.MUTED,height=20).grid(row=1,column=0,sticky="w")
        t.button(row,"Проект",lambda:self.launch(name,""),"quiet",width=77).grid(row=0,column=2)
        t.button(row,"Релизы",lambda:self.launch(name,"/releases"),"outline","next",width=100).grid(row=0,column=3,padx=6)
        t.button(row,"Убрать" if pinned else "Закрепить",lambda:self.pin(name),"soft",width=102).grid(row=0,column=4)

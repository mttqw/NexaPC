"""GTA VI shortcuts and a read-only capacity planner."""
import os
import shutil
import theme as t
from .base import Page

PORTWATCH = "https://portwatch-vi.xyz/"
LINKS = (
    ("Rockstar Games Launcher","Страница лаунчера Rockstar","https://socialclub.rockstargames.com/rockstar-games-launcher","Сайт"),
    ("Steam","Библиотека установленного клиента","steam://open/library","Открыть"),
    ("Epic Games Store","Установленный клиент Epic Games","com.epicgames.launcher://library","Открыть"),
)
NEWS = (
    ("Grand Theft Auto VI","Официальная страница Rockstar Games","https://www.rockstargames.com/VI","Сайт игры"),
    ("Portwatch VI","Сторонний сайт · portwatch-vi.xyz",PORTWATCH,"Перейти"),
)

def estimate(free, size, system):
    margin=10 if system else 0
    balance=free/1024**3-size-margin
    if balance<0:
        return f"Не хватает {-balance:.1f} ГБ" + (" с учётом резерва 10 ГБ" if margin else "")
    return f"После установки останется {balance+margin:.1f} ГБ" + (" · резерв 10 ГБ сохранён" if margin else "")

class GTAPage(Page):
    def __init__(self,app):
        super().__init__(app)
        for title,symbol,links in (("Лаунчеры","games",LINKS),("Новости GTA VI","branch",NEWS)):
            card,_=self.card(title,symbol)
            for i,(name,detail,url,button) in enumerate(links):
                if i: t.rule(card,2*i)
                row=self.row(card,2*i+1,(0 if not i else 13,13))
                info=t.frame(row)
                info.grid(row=0,column=0,sticky="ew")
                t.label(info,name,bold=True,height=22).grid(row=0,column=0,sticky="w")
                t.label(info,detail,"small",t.MUTED,height=21).grid(row=1,column=0,sticky="w")
                t.button(row,button,lambda link=url:self.open(link),"outline","next",width=131).grid(row=0,column=1)
        card,_=self.card("Хватит ли места?","ssd")
        row=self.row(card,1)
        t.label(row,"Введите свою оценку размера игры. На C: оставим запас 10 ГБ.",color=t.MUTED).grid(row=0,column=0,sticky="ew")
        bar=self.row(card,2,col=1)
        self.drives=["C:","D:","F:"] if app.isolated else [d[:2] for d in os.listdrives()]
        self.disk=t.combo(bar,self.drives,width=94)
        self.disk.set("F:" if "F:" in self.drives else self.drives[0])
        self.disk.grid(row=0,column=0)
        self.size=t.entry(bar,"Размер игры в ГБ")
        self.size.grid(row=0,column=1,padx=10,sticky="ew")
        t.button(bar,"Проверить",self.check,width=130).grid(row=0,column=2)
        self.result=t.label(self.row(card,3),"",bold=True)
        self.result.grid(row=0,column=0,sticky="w")

    def open(self,url):
        if self.app.isolated: return
        try: os.startfile(url)
        except OSError: self.app.error("Не удалось открыть ссылку. Проверьте установку клиента или браузера.")

    def check(self):
        drive=self.disk.get()
        value=self.size.get().strip()
        if drive not in self.drives or not value.isdecimal() or len(value)>5 or int(value)<1:
            return self.result.configure(text="Введите целое число от 1 до 99999 ГБ.")
        self.app.job("gta-space","Проверяем свободное место…",
                     lambda:estimate(shutil.disk_usage(drive+"/").free,int(value),drive=="C:"),
                     lambda msg:self.result.configure(text=drive+"   "+msg))

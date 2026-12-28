"""Technical City aggregate scores, December 2026. Slugs are the source links."""
import os
import theme as t
from .base import Page, clear

import json
from importlib.resources import files

DATA=json.loads(files(__package__).joinpath("catalog.json").read_text(encoding="utf8"))
SCORES={k:{slug:score for slug,name,score in rows} for k,rows in DATA.items()}
NAMES={k:{slug:name for slug,name,score in rows} for k,rows in DATA.items()}
SLUGS={k:{name:slug for slug,name,score in rows} for k,rows in DATA.items()}
OPTIONS={k:list(names) for k,names in SLUGS.items()}
del DATA
LABELS = {"cpu":"Процессор","gpu":"Видеокарта"}
MODES = {"Сборки":("cpu","gpu"),"Видеокарты":("gpu",),"Процессоры":("cpu",)}

def difference(a,b):
    return (max(a,b)/min(a,b)-1)*100

def verdict(pairs):
    if any(None in pair for pair in pairs):
        return "Недостаточно баллов для вывода", "Для части моделей нет балла в рейтинге. Нажмите «Нет балла», чтобы проверить страницу модели."
    wins={0 if a>b else 1 for a,b in pairs if a!=b}
    if not wins: return "Равные баллы", "У выбранных вариантов одинаковые оценки Technical City."
    if len(wins)>1:
        cpu="А" if pairs[0][0]>pairs[0][1] else "Б"
        gpu="Б" if cpu=="А" else "А"
        return f"ЦП сильнее у {cpu}, графика — у {gpu}", f"Для высокого разрешения присмотритесь к {gpu}. Для игр с упором в ЦП проверьте тесты модели {cpu}."
    winner="А" if 0 in wins else "Б"
    if len(pairs)==1:
        return f"Вариант {winner} впереди на {difference(*pairs[0]):.1f}%", "Разница по сводному баллу. В конкретной игре преимущество может отличаться."
    if pairs[0][0]==pairs[0][1]:
        return f"У {winner} выше балл видеокарты", "ЦП равны по баллам. Преимущество заметнее в играх, где нагрузка ложится на графику."
    if pairs[1][0]==pairs[1][1]:
        return f"У {winner} выше балл процессора", "Графика равна по баллам. При полной загрузке видеокарты прирост FPS может быть небольшим."
    return f"Сборка {winner} лидирует в обоих тестах", "Выше оценки и процессора, и видеокарты. Складывать эти проценты для прогноза FPS нельзя."

class ComparePage(Page):
    def __init__(self,app):
        super().__init__(app)
        self.pick={k:["",""] for k in LABELS}
        self.mode="Сборки"
        self.selectors={}

    def opened(self):
        if not self.cards:self.draw()

    def change(self,mode):
        self.mode=mode
        self.draw()
        self.scroll_top()

    def choose(self,key,i,label):
        self.pick[key][i]=SLUGS[key][label]
        self.draw()

    def swap(self):
        for key in MODES[self.mode]:self.pick[key].reverse()
        self.draw()

    def source(self,key,slug):
        if self.app.isolated or slug not in SCORES[key]: return
        try: os.startfile(f"https://technical.city/en/{key}/{slug}")
        except OSError: self.app.error("Не удалось открыть Technical City")

    def draw(self):
        clear(self.content)
        self.cards=0
        self.selectors.clear()
        card,head=self.card("Что сравниваем","monitor")
        for i,mode in enumerate(MODES):
            t.button(head,mode,lambda m=mode:self.change(m),"primary" if mode==self.mode else "quiet",width=126).grid(row=0,column=i+2,padx=2)
        bar=self.row(card,1)
        for i in (0,2): bar.grid_columnconfigure(i,weight=1,uniform="side")
        for i,letter in enumerate("АБ"):
            t.label(bar,("Сборка " if self.mode=="Сборки" else "Вариант ")+letter,"title").grid(row=0,column=i*2,sticky="w")
        t.button(bar,"",self.swap,"outline","transfer",width=40,height=30).grid(row=0,column=1,padx=12)
        pairs=[]
        for j,key in enumerate(MODES[self.mode]):
            options=OPTIONS[key]
            scores=[SCORES[key].get(s) for s in self.pick[key]]
            pairs.append(scores)
            for i,slug in enumerate(self.pick[key]):
                col=i*2
                line=1+j*4
                t.label(bar,LABELS[key],"small",t.MUTED).grid(row=line,column=col,sticky="w",pady=(10,2))
                box=t.combo(bar,options,lambda v,k=key,n=i:self.choose(k,n,v),width=220,catalog=key)
                self.selectors[key,i]=box
                box.set(NAMES[key].get(slug, "Выберите процессор…" if key=="cpu" else "Выберите видеокарту…"))
                box.grid(row=line+1,column=col,sticky="ew")
                if not slug: continue
                result=t.frame(bar)
                result.grid(row=line+2,column=col,sticky="ew",pady=(6,4))
                result.grid_columnconfigure(0,weight=1)
                known=None not in scores
                ahead=known and scores[i]>scores[1-i]
                title="Без сравнения" if not known else f"+{difference(*scores):.1f}%" if ahead else ("Поровну" if scores[0]==scores[1] else "База")
                t.label(result,title,"body",t.TEXT if ahead else t.MUTED,bold=ahead).grid(row=0,column=0,sticky="w")
                t.button(result,"Нет балла" if scores[i] is None else f"{scores[i]:.2f} / 100",lambda k=key,s=slug:self.source(k,s),"quiet","next",width=122,height=26).grid(row=0,column=1)
                gauge=t.progress(bar,t.PRIMARY if ahead or scores[0]==scores[1] else t.MUTED,height=5)
                gauge.set(scores[i]/max(scores) if known else 0)
                gauge.grid(row=line+3,column=col,sticky="ew")
        if any("" in self.pick[k] for k in MODES[self.mode]): return
        title,detail=verdict(pairs)
        summary,_=self.card(title,"pulse")
        t.label(self.row(summary,1),detail,height=32,wraplength=645).grid(row=0,column=0,sticky="ew")
        t.rule(summary,2)
        t.label(self.row(summary,3,(10,14)),"Technical City   •   Декабрь 2026     Нажмите на балл, чтобы открыть источник.","small",t.MUTED).grid(row=0,column=0,sticky="ew")

"""PUBG tools: external frame monitoring and read-only local configuration snapshots."""
import os
from pathlib import Path
from datetime import datetime
from zipfile import ZipFile, ZIP_DEFLATED
import theme as t
from modules.common import linked
from .game_hub import GamePage


def backup(saved, destination):
    config = saved / "Config" / "WindowsNoEditor"
    names = ("GameUserSettings.ini", "Input.ini", "Engine.ini", "Scalability.ini")
    if any(linked(p) for p in (saved, saved / "Config", config) if p.exists()):
        raise ValueError("Папка настроек недоступна")
    files = [p for name in names if (p := config / name).is_file()
             and not linked(p) and p.stat().st_size <= 8*1024*1024]
    if not files:
        raise ValueError("Файлы настроек PUBG не найдены")
    destination.mkdir(parents=True, exist_ok=True)
    path = destination / datetime.now().strftime("PUBG-%Y%m%d-%H%M%S-%f.zip")
    with path.open("xb") as stream:
        try:
            with ZipFile(stream, "w", ZIP_DEFLATED) as archive:
                for file in files:
                    archive.write(file, file.name)
        except Exception:
            stream.close()
            path.unlink(missing_ok=True)
            raise
    return path


class PUBGPage(GamePage):
    def __init__(self, app):
        super().__init__(app, "pubg")

    def section_items(self):
        return [("monitor","Монитор","pulse"), ("files","Файлы","folder")]

    def build_sections(self):
        self.card_container = self.sections["monitor"]
        self.performance()
        self.card_container = self.sections["files"]
        card, head = self.card("Настройки PUBG", "sliders")
        t.button(head,"Сохранить INI",self.snapshot,width=150).grid(row=0,column=2)
        t.label(self.row(card,1),"Копирует настройки и управление в ZIP. Файлы игры останутся без изменений.",
                "small",t.MUTED).grid(row=0,column=0,sticky="w")
        row=self.row(card,2,col=3)
        for i,(label,key) in enumerate([("Настройки","Config/WindowsNoEditor"),("Повторы","Demos"),("Копии","")]):
            t.button(row,label,lambda k=key:self.open_folder(k),"outline","folder",width=148).grid(row=0,column=i,padx=(0,8))

    def refresh(self):
        self.location.configure(text=str(self.game.root) if self.game else "Выберите папку PUBG с подпапкой TslGame")
        self.history()
        self.status()

    @property
    def saved(self):
        return Path(os.environ["LOCALAPPDATA"]) / "TslGame" / "Saved"

    def snapshot(self):
        if not self.app.isolated:
            self.app.job("pubg-backup","Сохранение настроек PUBG…",
                         lambda:backup(self.saved,self.folder / "pubg" / "backups"),
                         lambda _:self.app.note("Копия сохранена. Откройте «Файлы» → «Копии»."))

    def open_folder(self,key):
        if self.app.isolated:
            return
        path=self.saved / key if key else self.folder / "pubg" / "backups"
        if not path.is_dir():
            return self.app.note("Папка пока не создана")
        os.startfile(path)

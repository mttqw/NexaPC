"""Build a headless service from the same controllers as NexaPC 1. No Tk widgets are created."""
import ast
from pathlib import Path
import sys
import re
from zipfile import ZipFile, ZIP_DEFLATED

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
sys.path.insert(0, str(ROOT))
import theme
from PIL import Image, ImageDraw

def read(name):
    return (ROOT / name).read_text(encoding="utf-8-sig")

def methods(filename, cls, *names):
    src = read(filename)
    node, = [n for n in ast.parse(src).body if isinstance(n, ast.ClassDef) and n.name == cls]
    selected = {n.name: n for n in node.body if isinstance(n, ast.FunctionDef)}
    return "\n\n".join("\n".join(src.splitlines()[selected[k].lineno-1:selected[k].end_lineno]) for k in names)

def main():
    art = BASE / "ui"
    theme.logo().save(art / "logo.png")
    theme.logo().save(art / "NexaPC.ico",sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128)])
    # Render only the header highlight. The rail uses native Slint gradients.
    from PIL import ImageFilter, ImageChops
    size=(864,400)
    scale=5
    mask=Image.new("L",tuple(n*scale for n in size))
    pen=ImageDraw.Draw(mask)
    prev=None
    for i in range(4301):
        t=i/4300
        pt=(round((394+430*t)*scale),round((58-49*t**2.85)*scale))
        alpha=min(1,t*4,(1-t)*5)
        if prev and prev!=pt:
            pen.line((prev,pt),fill=round(255*alpha),width=6)
        prev=pt
    line=mask.resize(size,Image.Resampling.LANCZOS)
    glow=line.filter(ImageFilter.GaussianBlur(4)).point(lambda v:v*2)
    bloom=line.filter(ImageFilter.GaussianBlur(12)).point(lambda v:v*3)
    alpha=ImageChops.add(line,ImageChops.add(glow,bloom))
    for mode,ink in (("dark",255),("light",40)):
        art_layer=Image.new("RGBA",size,(ink,ink,ink,0))
        art_layer.putalpha(alpha)
        art_layer.crop((0,0,864,61)).save(art / ("header-"+mode+".png"))
    tokens = read("theme.py")
    icons = sorted(set(re.findall('name == "([a-z0-9]+)"',tokens)))
    icons.append("home")
    home=Image.new("RGBA",(96,96))
    draw=ImageDraw.Draw(home)
    draw.line([(12,42),(48,12),(84,42),(84,81),(59,81),(59,55),(37,55),(37,81),(12,81),(12,42)],
              fill="white",width=8,joint="curve")
    branch=Image.new("RGBA",(96,96))
    pen=ImageDraw.Draw(branch)
    pen.line([(26,32),(26,64)],fill="white",width=8)
    pen.line([(26,62),(39,51),(63,47),(70,39),(70,32)],fill="white",width=8,joint="curve")
    for x,y in ((26,20),(26,76),(70,20)):
        pen.ellipse((x-12,y-12,x+12,y+12),outline="white",width=7)
    gamepad=Image.new("RGBA",(96,96))
    pen=ImageDraw.Draw(gamepad)
    pen.line([(32,20),(64,20),(78,28),(89,68),(84,76),(74,76),(60,61),(36,61),(22,76),(12,76),(7,68),(18,28),(32,20)],fill="white",width=7,joint="curve")
    pen.line([(21,42),(43,42)],fill="white",width=7)
    pen.line([(32,31),(32,53)],fill="white",width=7)
    for x,y in ((59,46),(70,36)): pen.ellipse((x-4,y-4,x+4,y+4),fill="white")
    icons.extend(["branch","games"])
    extra = {"home":home,"branch":branch,"games":gamepad}
    for name in ("speaker","muted"):
        icons.append(name)
        icon=Image.new("RGBA",(96,96))
        pen=ImageDraw.Draw(icon)
        pen.line([(10,36),(27,36),(45,20),(45,76),(27,60),(10,60),(10,34)],fill="white",width=7,joint="curve")
        if name=="speaker":
            for r in (23,40):
                pen.arc((45-r,48-r,45+r,48+r),-43,43,fill="white",width=7)
        else:
            for y in (36,60):
                pen.line([(61,y),(85,96-y)],fill="white",width=7)
        extra[name]=icon
    (art / "icons.txt").write_text("\n".join(icons))
    (art / "icons.bin").write_bytes(b"".join((extra[k] if k in extra else theme._draw_icon(k, "#ffffff")).resize(
        (48,48),Image.Resampling.LANCZOS).tobytes() for k in icons))
    # Source-only zip keeps the renderer independent of the original CustomTkinter runtime.
    with ZipFile(BASE / "engine.pyz","w",ZIP_DEFLATED) as pkg:
        pkg.write(BASE/"engine/en.json","panels/en.json")
        pkg.write(BASE/"engine/uk.json","panels/uk.json")
        emit_lang=read(BASE/"engine/language.py")
        pkg.writestr("language.py",emit_lang)
        pkg.write(BASE/"engine/catalog.json","panels/catalog.json")
        def emit(name, source):
            compile(source,name,"exec")
            pkg.writestr(name,source)
        for f in (ROOT / "modules").glob("*.py"):
            code = read(f).replace('ROOT = Path(__file__).resolve().parents[1]',
                                  'ROOT = Path(os.environ.get("NEXA_DATA_ROOT", Path(__file__).resolve().parents[2].parent))')
            if f.name == "windows_startup.py":
                code = code.replace("(Join-Path $env:NEXAPC_SHORTCUT_ROOT 'bin/NexaPC.ico')", "$env:NEXA_BINARY")
                code = code.replace('str(ROOT / ".venv/Scripts/pythonw.exe")','os.environ["NEXA_BINARY"]')
                code = code.replace('["-E", "-s", str(ROOT / "main.py"), "--tray"]','["--tray"]')
                code = code.replace("Join-Path $env:NEXAPC_SHORTCUT_ROOT 'start.bat'","$env:NEXA_BINARY").replace("'NexaPC Suite.lnk'", "'NexaPC.lnk'")
                code = code.replace('return run("schtasks.exe", "/query", "/tn", identity()[1], check=False).returncode == 0',
                    'result = run("schtasks.exe", "/query", "/tn", identity()[1], "/xml", check=False)\n'
                    '    if result.returncode: return False\n'
                    '    root = ET.fromstring(result.stdout.decode("utf-16") if result.stdout.startswith(b"\\xff\\xfe") else result.stdout.replace(b"\\x00",b"").decode("utf-8", "replace"))\n'
                    '    return Path(root.findtext(".//{*}Command", "")) == Path(os.environ["NEXA_BINARY"])')
            if f.name=="tray_hotkeys.py":
                code="from language import tr\n"+re.sub(r'pystray.MenuItem\("([^"]+)",',r'pystray.MenuItem(lambda item: tr("\1"),',code)
            emit("modules/"+f.name,code)
        emit("panels/__init__.py","")
        for f in (ROOT / "views").glob("*.py"):
            if f.stem in ("base","motion","rendering","__init__"):
                continue
            src = read(f).replace("import theme as t","import controls as t")
            src = src.replace("from tkinter import ", "from controls import ").replace("import customtkinter as ctk","")
            src = src.replace("ctk.CTkTextbox(", "t.textbox(")
            src = src.replace('        self.bind("<Configure>", self.resize_maps, add="+")','')
            if f.name=="help_panel.py":
                src=src.replace("            for i, (key, name, title, body)", "            import language\n            if language.english or language.ukrainian: topics=[(None,'',*item) for item in language.HELP[index]]\n            for i, (key, name, title, body)")
            emit("panels/"+f.name, src)
        emit("panels/base.py",read(BASE/"engine/base.py")+"\n"+methods("views/base.py","Page","card","row","opened").replace(
            "    def row(","    @staticmethod\n    def row("))
        styles = tokens[tokens.index("BG = "):tokens.index("@lru_cache")]
        base_art = tokens[tokens.index("def fps_chart"):tokens.index("@lru_cache(maxsize=1)")]
        base_art = base_art.replace("ctk.CTkImage(light_image=draw(0), dark_image=draw(1), size=(560, 72))","picture(draw(1),560,72,draw(0))")
        styles += "\nSIZES.update(body=14,small=13,tiny=12)\n"
        emit("controls.py",read(BASE/"engine/controls.py").replace("# TOKENS",styles+"\n"+base_art))
        src = read(BASE / "engine/service.py").replace("    # BOOST",methods("app_ui.py","App","toggle_boost"))
        emit("__main__.py",src)

if __name__ == "__main__":
    main()

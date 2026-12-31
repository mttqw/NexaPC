from pathlib import Path
import runpy
import pytest
import sys

ROOT=Path(__file__).resolve().parent

@pytest.fixture
def service(tmp_path,monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT/"engine.pyz"))
    code=runpy.run_path(str(ROOT/"engine.pyz"),run_name="test_bridge")
    app=code["Service"](tmp_path,True)
    monkeypatch.setitem(app.render.__globals__,"send",lambda **kw:None)
    return app

def test_notification_from_tray(service,monkeypatch):
    sent=[]
    monkeypatch.setitem(service.note.__globals__,"send",lambda **kw:sent.append(kw))
    service.hidden=True
    service.note("Ускорение включено",notify=True)
    service.error("Ошибка")
    assert sent==[dict(notice="Ускорение включено",problem=False),dict(notice="Ошибка",problem=True)]
    service.hidden=False
    service.action("snip")
    assert sent[-1]==dict(event="print")

def test_sound_toggle(service,monkeypatch):
    import json
    sent=[]
    monkeypatch.setitem(service.note.__globals__,"send",lambda **kw:sent.append(kw))
    for enabled in (False,True):
        service.command(dict(op="sound"))
        assert sent[-2]==dict(sound=enabled)
        assert json.loads(service.settings_path.read_text(encoding="utf-8"))["notification_sound"]==enabled

def test_resource_deltas(service):
    from unittest.mock import Mock
    from contextlib import nullcontext
    import psutil
    def proc(pid,start,seconds,kb):
        p=Mock(pid=pid)
        p.oneshot.side_effect=nullcontext
        p.create_time.return_value=start
        p.cpu_times.return_value=Mock(user=seconds,system=0.)
        p.memory_info.return_value=Mock(rss=32*1048576)
        p.io_counters.return_value=Mock(read_bytes=kb*1024,write_bytes=0)
        return p
    prior,first=service.usage([proc(1,1,4,10),proc(2,2,3,2)],{},2,4)
    assert first==dict(ram=64,cpu=None,io=None)
    gone=proc(3,1,1,1)
    gone.cpu_times.side_effect=psutil.NoSuchProcess(3)
    _,usage=service.usage([proc(1,1,5,20),proc(2,3,80,120),gone],prior,2,4)
    assert usage==dict(ram=64,cpu=12.5,io=5)

def test_pages_help_and_sections(service):
    app=service
    for width in (726,876,1140):
        app.command(dict(op="resize",width=width,height=544))
        for i in range(12):
            app.select(i)
            p=app.page(i)
            for k in getattr(p,"tabs",[None]):
                if k: p.section(k)
                app.render()
                data=app.last_frame[1]
                assert len(data)>4
                assert max(v["x"]+v["w"] for v in data)<=width+2,(i,k)
                assert all(v["y"]>=0 and v["w"]>0 for v in data)
                assert app.last_frame[2]>=max(v["y"]+v["h"] for v in data)
            app.command(dict(op="help"))
            app.render()
            assert app.help_open and app.actions
            app.command(dict(op="help"))
        app.select(-1)
        app.render()
        assert not app.actions

def test_gta(service,monkeypatch):
    from panels.gta import PORTWATCH,estimate
    from unittest.mock import Mock
    assert "Не хватает 5.0" in estimate(105*1024**3,100,True)
    assert "останется 5.0" in estimate(105*1024**3,100,False)
    service.select(8)
    op=Mock()
    monkeypatch.setattr("os.startfile",op)
    monkeypatch.setattr(service,"isolated",False)
    service.page(8).open(PORTWATCH)
    op.assert_called_once_with("https://portwatch-vi.xyz/")

def test_github(service,monkeypatch):
    from panels.github import repo_name,TOOLS
    from unittest.mock import Mock
    for invalid in ["https://github.com.evil/abc/repo","a/..","a/b/c","file:///tmp/file","a/b?x=1"]:
        assert not repo_name(invalid)
    service.select(7)
    service.render()
    p=service.page(7)
    assert service.last_frame[2]>service.height
    p.entry.set("https://github.com/microsoft/PowerToys.git")
    p.add()
    p.entry.set("MICROSOFT/powertoys")
    p.add()
    assert p.pins==["microsoft/PowerToys"]
    op=Mock()
    monkeypatch.setattr("os.startfile",op)
    monkeypatch.setattr(service,"isolated",False)
    p.launch(p.pins[0],"/releases")
    op.assert_called_once_with("https://github.com/microsoft/PowerToys/releases")
    p.pin(p.pins[0])
    assert service.settings["github_repos"]==[]
    assert TOOLS[0][0]=="ShyVortex/dlss-unlocked"
    assert all(repo_name(name)==name for name,_,_ in TOOLS)

def test_selection_and_input(service):
    service.select(0)
    service.render()
    page=service.page(0)
    assert page.clean_btn.cget("fg_color")=="#DC2626"
    service.command(dict(op="input",id=page.limit.id,value="15 ГБ"))
    service.command(dict(op="input",id=page.game_path.id,value="D:/World_of_Tanks_EU"))
    assert page.limit.get()=="15 ГБ"
    assert page.game_path.get()=="D:/World_of_Tanks_EU"
    check=next(v for v in service.actions.values() if v.kind=="check")
    before=check.cget("variable").get()
    service.command(dict(op="input",id=check.id))
    assert check.cget("variable").get()!=before
    service.select(3)
    service.render()
    service.command(dict(op="input",id=check.id))
    assert check.cget("variable").get()!=before
    service.select(0)
    assert page is service.page(0)

def test_bridge_core_paths(service):
    m=sys.modules["modules.common"]
    assert m.ROOT==ROOT.parent
    assert m.DATA==ROOT.parent/"data"
    assert service.data!=m.DATA

def test_compare_modes(service,monkeypatch):
    from panels.compare import SCORES,MODES,NAMES,verdict,difference
    from unittest.mock import Mock
    assert difference(10,15)==50
    assert verdict([(10,10),(20,20)])[0]=="Равные баллы"
    assert "ЦП сильнее у А" in verdict([(20,10),(10,20)])[0]
    assert "Сборка Б" in verdict([(10,15),(20,32)])[0]
    service.select(9)
    page=service.page(9)
    for mode,keys in MODES.items():
        page.change(mode)
        service.render()
        assert len(page.selectors)==2*len(keys)
        for key in keys:
            for slug in list(SCORES[key])[::170]+[list(SCORES[key])[-1]]:
                node=page.selectors[key,0]
                node.interact(NAMES[key][slug])
                assert page.pick[key][0]==slug
                assert page.selectors[key,0].get()==NAMES[key][slug]
            prev=page.pick[key].copy()
            page.swap()
            assert page.pick[key]==prev[::-1]
    op=Mock()
    monkeypatch.setattr("os.startfile",op)
    monkeypatch.setattr(service,"isolated",False)
    page.source("gpu","GeForce-RTX-3050-6-GB")
    op.assert_called_once_with("https://technical.city/en/gpu/GeForce-RTX-3050-6-GB")

def test_languages(service):
    import re,json
    import language
    service.command({"op":"language"})
    assert language.english and json.loads(service.settings_path.read_text(encoding="utf8"))["language"]=="en"
    for i in range(12):
        service.select(i)
        page=service.page(i)
        for k in getattr(page,"tabs",[None]):
            if k:page.section(k)
            service.render()
            for item in service.last_frame[1]:
                assert not re.search("[а-яА-Я]",item["text"]+item["hint"]), item["text"]
        service.command({"op":"help"})
        service.render()
        assert not any(re.search("[а-яА-Я]",r["text"]) for r in service.last_frame[1])
        service.command({"op":"help"})
    service.select(0)
    service.render()
    service.command(dict(op="input",id=service.page(0).limit.id,value="15 GB"))
    assert service.page(0).limit.get()=="15 ГБ"
    service.command({"op":"language"})
    service.render()
    assert language.ukrainian and service.settings["language"]=="uk"
    assert any(r["text"]=="Сканувати" for r in service.last_frame[1])
    service.command({"op":"language"})
    service.render()
    assert not language.english and not language.ukrainian
    assert any(r["text"]=="Сканировать" for r in service.last_frame[1])

def test_mouse_session(service):
    from modules.mouse_response import PointerSession, estimate
    values = [6, 10, 1]
    def api(new=None):
        if new is not None:
            values[:] = new
        return tuple(values)
    pointer = PointerSession(api)
    pointer.disable()
    assert values == [6,10,0]
    pointer.disable()
    pointer.restore()
    assert values == [6,10,1]
    pointer.disable()
    values[:] = [8,12,1]
    pointer.restore()
    assert values == [8,12,1]
    assert estimate([0,1,250,250,251,249,250,800]) == 1000
    with pytest.raises(ValueError):
        estimate([0]*16)

def test_tray_navigation(service,monkeypatch):
    sent=[]
    monkeypatch.setitem(service.note.__globals__,"send",lambda **kw:sent.append(kw))
    service.action("tray-panel",(-450,860))
    assert sent[-1] == dict(event="tray-panel",x=-450,y=860,recording=False,**service.tray_summary())
    service.hidden=True
    service.command(dict(op="tray-action",value="mouse"))
    assert service.current==4 and service.page(4).current_section=="monitor"
    assert not service.hidden
    service.command(dict(op="tray-action",value="clips"))
    assert service.current==3
    service.command(dict(op="tray-action",value="theme"))
    assert not service.dark

def test_right_click(service,monkeypatch):
    from modules import tray_hotkeys
    from unittest.mock import Mock
    post=Mock()
    tray=tray_hotkeys.Tray(None,post,custom=True)
    user=Mock()
    monkeypatch.setattr(tray_hotkeys.ct.windll,"user32",user)
    tray.icon._on_notify(0,0x205)
    post.assert_called_once_with("tray-panel",(0,0))
    tray.icon._on_notify(0,0x202)
    post.assert_called_with("open")

def test_frame_priority(service):
    from modules.booster import Task, GameGpuPriority
    from unittest.mock import Mock
    api = Mock()
    state = [2]
    task = Task(123,4,"cs2.exe",0)
    def gpu(process,value=None):
        if value is not None:
            state[0]=value
        return state[0]
    api.gpu.side_effect = gpu
    mode = GameGpuPriority(api)
    mode.apply(task)
    assert state[0]==3
    mode.restore()
    assert state[0]==2
    mode.apply(task)
    state[0]=4
    mode.restore()
    assert state[0]==4
    mode.apply(task)
    assert state[0]==4 and mode.saved is None
    mode.restore()
    state[0]=2
    mode.apply(task)
    api.get.return_value=None
    api.gpu.reset_mock()
    mode.restore()
    api.gpu.assert_not_called()
    api.get.return_value=True
    api.gpu.side_effect=lambda *args:2
    with pytest.raises(OSError):
        mode.apply(task)
    assert mode.task is None
    service.toggle_latency()
    assert service.settings["frame_priority"]
    service.toggle_latency()
    assert not service.settings["frame_priority"]


def test_update_versions_and_download(service, tmp_path, monkeypatch):
    from modules import updates
    import io,hashlib
    content=b"MZ"+b"x"*600000
    asset=dict(name="NexaPC.0.6.10.exe",size=len(content),
               digest="sha256:"+hashlib.sha256(content).hexdigest(),
               browser_download_url="https://github.com/mttqw/NexaPC/releases/download/v0.6.10/NexaPC.0.6.10.exe")
    data=dict(tag_name="v0.6.10",assets=[asset],body="## Release notes\n- **Faster**")
    assert updates.release(data,"0.6.10") is None
    assert updates.release(data,"0.7.0") is None
    assert updates.release(dict(data,prerelease=True),"0.6.9") is None
    info=updates.release(data,"0.6.9")
    assert info["notes"]=="- Faster"
    mixed=updates.release(dict(data,body=data["body"]+"\n• Обновление готово\n- Faster again"),"0.6.9")
    assert updates.localized_notes(mixed,False)=="• Обновление готово"
    assert updates.localized_notes(mixed,True)=="- Faster\n- Faster again"
    assert "Русского" in updates.localized_notes(info, False)
    bilingual = updates.release(dict(data, body=data["body"] + "\n<!-- nexa:ru\n- Быстрее\n-->"),"0.6.9")
    assert updates.localized_notes(bilingual, False) == "- Быстрее"
    assert updates.localized_notes(bilingual, True) == "- Faster"
    monkeypatch.setattr(updates,"fetch",lambda url:io.BytesIO(content))
    progress=[]
    path=updates.download(info,tmp_path,progress.append)
    assert path.read_bytes()==content and progress[-1]==100
    path.unlink()
    for invalid in [dict(info,digest="0"*64), dict(info,size=5),dict(info,size=len(content)+1)]:
        with pytest.raises(ValueError):
            updates.download(invalid,tmp_path,progress.append)
    assert not list(tmp_path.glob("*.part"))
    with pytest.raises(ValueError):
        updates.validate_url("https://github.com.example.org/file.exe")
    asset["digest"]=None
    with pytest.raises(ValueError):
        updates.release(data,"0.6.9")

def test_update_postpone_and_skip(service,monkeypatch):
    events=[]
    monkeypatch.setitem(service.note.__globals__,"send",lambda **kw:events.append(kw))
    info=dict(number="0.7.0",notes="Updates")
    service.sessions.pids={"cs2":123}
    service.checked_update(info,False,False)
    assert not service.prompted
    service.sessions.pids.clear()
    service.render()
    assert service.prompted
    service.update_choice(1,"0.7.0")
    service.render()
    assert not service.prompted
    service.prompt_update(True)
    assert service.prompted
    service.update_choice(0,"0.7.0")
    service.checked_update(info,False,False)
    assert not service.prompted
    service.checked_update(info,True,False)
    assert service.prompted
    service.sessions.pids={"rust":123}
    service.render()
    assert not service.prompted


def test_scan_uses_inline_status(service, monkeypatch):
    from modules.cleaner import Report, GROUPS
    events = []
    monkeypatch.setitem(service.note.__globals__, "send", lambda **kw: events.append(kw))
    results = {key: Report(1024) for key in GROUPS}
    next(iter(results.values())).skipped = 1
    service.job("storage", "scan", lambda: results, service.page(0).scanned)
    finish, args = service.events.get(timeout=3)
    finish(*args)
    assert service.status.startswith("*")
    assert not any("notice" in event for event in events)


def test_fps_profiles(service,monkeypatch):
    from panels import fps
    service.select(10)
    page=service.page(10)
    page.choose("cpu","AMD Ryzen 5 5600")
    page.choose("gpu","NVIDIA GeForce RTX 4060")
    service.render()
    assert len(fps.GAMES)>=20
    for game in fps.GAMES:
        assert fps.estimate(game,12,46,"1080p")[0]>=fps.estimate(game,12,46,"2160p")[0]
    assert fps.estimate("Rust",None,20,"1080p") is None
    page.choose("game","Rust")
    service.render()
    assert any(v["text"].endswith(" FPS") and "–" in v["text"] for v in service.last_frame[1])
    assert fps.model("cpu","AMD Ryzen 5 5600 6-Core Processor")=="Ryzen-5-5600"
    assert not fps.model("gpu","Unknown GPU")

def test_blank_compare(service):
    service.select(9)
    assert all(not any(pair) for pair in service.page(9).pick.values())
    assert all(node.get().startswith("Выберите") for node in service.page(9).selectors.values())


def test_pin_target(service,tmp_path,monkeypatch):
    from modules import windows_startup as ws
    from unittest.mock import Mock
    invoke=Mock()
    monkeypatch.setattr(ws,"ROOT",tmp_path)
    monkeypatch.setattr(ws,"run",invoke)
    ws.shortcut(Mock(),start=True)
    assert invoke.call_args.kwargs["env"]["NEXA_START"]=="1"
    script=invoke.call_args.args[-1]
    assert "GetFolderPath('Programs'" in script
    assert "$link.TargetPath = $env:NEXA_BINARY" in script
    assert "/select," in script


def test_pubg(service,tmp_path):
    from panels.pubg import backup
    from modules.game_profiles import discover
    from zipfile import ZipFile
    steam=tmp_path/"Steam"
    root=steam/"steamapps/common/PUBG"
    exe=root/"TslGame/Binaries/Win64/TslGame.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    game=discover({},steam)["pubg"]
    assert game.exe==exe
    service.sessions.discovered({"pubg":game})
    service.select(11)
    service.render()
    assert service.page(11).game==game
    saved=tmp_path/"Saved"
    config=saved/"Config/WindowsNoEditor"
    config.mkdir(parents=True)
    (config/"Input.ini").write_bytes(b"bind")
    (config/"Secret.ini").write_bytes(b"private")
    with ZipFile(backup(saved,tmp_path/"backups")) as z:
        assert z.namelist()==["Input.ini"]
        assert z.read("Input.ini")==b"bind"


def test_quiet_match_resume_and_hotkeys(service,monkeypatch):
    from unittest.mock import Mock
    scan, save, boost = Mock(), Mock(), Mock()
    monkeypatch.setattr(service.page(0),"scan",scan)
    monkeypatch.setattr(service.page(3),"save",save)
    monkeypatch.setattr(service,"toggle_boost",boost)
    service.awaiting_games=True
    service.set_quiet(True)
    service.auto_scan()
    service.sessions.sync({"cs2":123,"pubg":456})
    service.job("rust-assets","scan",Mock())
    assert service.quiet and "rust-assets" in service.deferred
    service.action("save")
    service.action("boost")
    save.assert_called_once()
    boost.assert_called_once()
    service.sessions.sync({"pubg":456})
    assert service.quiet
    scan.assert_not_called()
    resume=Mock()
    service.deferred["rust-assets"]=resume
    service.sessions.sync({})
    service.sessions.sync({})
    assert not service.quiet
    scan.assert_called_once()
    resume.assert_called_once()

def test_quiet_update_and_status(service, monkeypatch):
    service.sessions.pids={"cs2":123}
    service.set_quiet(True)
    monkeypatch.setattr(service,"isolated",False)
    service.check_update(False)
    assert "update" in service.deferred and not service.checking
    service.booster.state={"plan":"old","actions":[{"priority":32,"task":{"pid":123}},
        {"gpu":False,"priority":32,"task":{"pid":75}},{"gpu":True,"priority":1,"task":{"pid":75}}]}
    status=service.tray_summary()
    assert status["detected_game"]=="Counter-Strike 2"
    assert "CPU ↑" in status["effects"] and "Фон ↓ 1" in status["effects"]
    assert "Питание" not in status["effects"]
    service.booster.state["power_applied"]=True
    assert "Питание" in service.tray_summary()["effects"]
    service.deferred.clear()
    service.set_quiet(False)
    assert not service.quiet

def test_clip_controls(service,monkeypatch):
    from unittest.mock import Mock
    page=service.page(3)
    service.select(3)
    service.tray=Mock()
    page.bind_key()
    assert page.capturing
    page.finish_key("ctrl+f9")
    service.tray.bind.assert_called_once_with("save","ctrl+f9")
    assert service.settings["hotkey"]=="ctrl+f9"
    page.quality.interact("4K")
    page.fps.interact("120 FPS")
    assert service.settings["clip_profile"]=="4K / 120 FPS"
    assert "тестовый" in page.warning.cget("text")
    page.hdr_switch.interact("")
    assert service.settings["clip_hdr"]
    page.options["pubg"].set(True)
    page.choose_games()
    assert service.settings["clip_games"]==["pubg"]
    service.render()

def test_save_single_key_capture_and_restore(service,monkeypatch):
    from unittest.mock import Mock
    from modules import tray_hotkeys
    page=service.page(3)
    service.select(3)
    service.tray=Mock()
    pressed={120}
    monkeypatch.setattr(tray_hotkeys.ct.windll.user32,"GetAsyncKeyState",lambda key:32768 if key in pressed else 0)
    page.bind_key()
    page.read_key()
    assert page.capturing and page.pending_key=="f9"
    pressed.clear()
    page.read_key()
    assert not page.capturing and service.settings["hotkey"]=="f9"
    service.tray.bind.assert_called_once_with("save","f9")
    page.save=Mock()
    service.action("save")
    page.save.assert_not_called()
    service.replay=Mock(active=True)
    service.action("save")
    page.save.assert_called_once()
    page.bind_key()
    pressed.add(27)
    page.read_key()
    assert not page.capturing and service.settings["hotkey"]=="f9"

def test_encoder_choice(service):
    page=service.page(3)
    assert page.encoder.get()=="Авто"
    for label,key in [("AMD AMF","amf"),("NVIDIA NVENC","nvenc"),("Авто","auto")]:
        page.encoder.interact(label)
        assert service.settings["clip_encoder"]==key
    assert not service.page(0).selected["amd"].get()

@pytest.mark.parametrize("width", [740, 876, 1640])
def test_replay_games_equal_spacing(service, width):
    service.width = width
    service.select(3)
    service.render()
    games = [v for v in service.last_frame[1] if v["kind"] == "check" and
             v["text"] in ("Counter-Strike 2", "World of Tanks", "Rust", "PUBG")]
    assert len(games) == 4
    steps = [right["x"] - left["x"] for left, right in zip(games, games[1:])]
    assert max(steps) - min(steps) <= 1
    assert games[0]["w"] >= 140
    assert games[-1]["x"] + games[-1]["w"] <= width

def test_overlay_shortcut_collision_and_capture(service, monkeypatch):
    from unittest.mock import Mock
    from modules import tray_hotkeys
    service.select(12)
    page = service.page(12)
    service.tray = Mock()
    service.error = Mock()
    page.finish_key("alt+f10")
    assert "совпадают" in service.error.call_args.args[0]
    assert "overlay_key" not in service.settings
    service.tray.bind.assert_not_called()
    pressed = {120}
    monkeypatch.setattr(tray_hotkeys.ct.windll.user32,"GetAsyncKeyState",lambda key:32768 if key in pressed else 0)
    page.bind_key()
    page.read_key()
    assert page.pending_key == "f9"
    pressed.clear()
    page.read_key()
    assert service.settings["overlay_key"] == "f9"
    service.page(3).finish_key("f9")
    assert service.error.call_count == 2
    assert "hotkey" not in service.settings
    service.tray.bind.assert_called_once_with("overlay","f9")
    with pytest.raises(ValueError,match="совпадают"):
        tray_hotkeys.check_conflict("shift+ctrl+f7","ctrl+shift+f7")


def test_overlay_settings_and_session(service, monkeypatch):
    from unittest.mock import Mock
    from modules.performance import FrameMonitor
    from modules.fps_overlay import Overlay
    monkeypatch.setattr(FrameMonitor,"start",lambda m:None)
    monkeypatch.setattr(Overlay,"set_corner",lambda o,c:setattr(o,"corner",c))
    service.job = Mock()
    service.select(12)
    page = service.page(12)
    page.position.interact("Справа снизу")
    page.flags["ms"].set(True)
    page.choose("ms")
    sessions = service.sessions
    sessions.toggle_overlay(456)
    m = sessions.monitors["manual"]
    assert m.pid == 456 and m.overlay_only and m.overlay.corner == "br"
    assert m.overlay.fields == ("fps","ms")
    assert not sessions.pids
    sessions.toggle_overlay(456)
    assert not sessions.monitors
    sessions.pids["cs2"] = 123
    sessions.set_overlay("cs2",True)
    m = sessions.monitors["cs2"]
    assert m.overlay_only
    sessions.start_monitor("cs2",measure=True)
    sessions.toggle_overlay(123)
    assert not m.overlay.corner and sessions.monitors["cs2"] is m and m.measure.is_set()
    service.render()

def test_presentmon_offer_and_retry(service, monkeypatch):
    from unittest.mock import Mock
    from panels import overlay
    page = service.page(12)
    service.select(12)
    monkeypatch.setattr(overlay.performance, "presentmon_ready", lambda: False)
    ask = Mock(return_value=False)
    monkeypatch.setattr(overlay.messagebox, "askyesno",ask)
    service.job = Mock()
    page.check_install()
    page.check_install()
    ask.assert_called_once()
    assert page.setup.visible and not page.bar.visible
    service.job.assert_not_called()
    page.install()
    assert page.bar.visible and page.install_btn.cget("state") == "disabled"
    page.reset_install()
    assert page.install_btn.cget("state") == "normal"
    service.sessions.start_monitor = Mock()
    service.sessions.pids["cs2"] = 10
    page.pending.update(cs2=(10,True,False),rust=(14,False,False))
    page.installed(None)
    service.sessions.start_monitor.assert_called_once_with("cs2",measure=True,overlay_only=False)
    assert not page.setup.visible


def test_presentmon_download(service,tmp_path,monkeypatch):
    import io, hashlib
    from modules import performance, updates
    target = tmp_path/"bin"/"PresentMon.exe"
    target.parent.mkdir()
    target.write_bytes(b"old")
    monkeypatch.setattr(performance,"PRESENTMON",target)
    payload = b"MZ"+bytes(421310)
    monkeypatch.setattr(updates,"fetch",lambda url:io.BytesIO(payload))
    with pytest.raises(RuntimeError):
        performance.install_presentmon(lambda _:None)
    assert target.read_bytes() == b"old" and list(target.parent.iterdir()) == [target]
    monkeypatch.setattr(performance,"DIGEST",hashlib.sha256(payload).hexdigest())
    progress = []
    performance.install_presentmon(progress.append)
    assert progress[-1] == 100 and performance.presentmon_ready()
    monkeypatch.setattr(updates,"fetch",lambda url:pytest.fail("duplicate download"))
    performance.install_presentmon(progress.append)


def test_shortcut_and_pin_routes(service,monkeypatch):
    from unittest.mock import Mock
    monkeypatch.setattr(service,"isolated",False)
    service.job = Mock()
    for name in ("shortcut","pin"):
        service.command(dict(op=name))
        assert service.job.call_args.args[0]==name

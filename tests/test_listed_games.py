from unittest.mock import Mock
from modules.game_sessions import Sessions, processes
from modules.game_profiles import Game

def setup_service(tmp_path, exe):
    app=Mock(data=tmp_path,jobs={},exiting=False,settings={"executables":[str(exe)]})
    app.booster.active=False
    return Sessions(app)

def process(exe, pid):
    p=Mock(info={"name":exe.name},pid=pid)
    p.exe.return_value=str(exe)
    return p

def test_custom_exe_and_same_name_elsewhere(tmp_path,monkeypatch):
    game=tmp_path/"SteamApps"/"Stumble Guys.exe"
    s=setup_service(tmp_path,game)
    other=tmp_path/game.name
    monkeypatch.setattr("modules.game_sessions.psutil.process_iter",lambda _: [process(game,46),process(other,47)])
    active=processes({},s.listed())
    assert list(active.values())==[46]
    s.sync(active)
    s.app.toggle_boost.assert_called_once_with(automatic=game)
    s.app.booster.active=True
    s.sync(active)
    s.app.settings["executables"]=[]
    s.sync(active)
    s.app.toggle_boost.assert_called_with(restore=True)
    assert s.auto_owner is None

def test_game_profile_respects_disable_and_manual_stop(tmp_path,monkeypatch):
    game=Game("cs2",tmp_path)
    s=setup_service(tmp_path,game.exe)
    s.games["cs2"]=game
    monkeypatch.setattr("modules.game_sessions.psutil.process_iter",lambda _: [process(game.exe,100)])
    active=processes(s.games,s.listed())
    assert active=={"cs2":100}
    s.app.settings["cs2_boost"]=False
    s.sync(active)
    s.app.toggle_boost.assert_not_called()
    s.app.settings["cs2_boost"]=True
    s.sync(active)
    s.app.toggle_boost.assert_called_once_with(automatic=game.exe)
    s.manual_override()
    s.sync(active)
    assert s.app.toggle_boost.call_count==1
    s.sync({})
    s.sync({"cs2":101})
    assert s.app.toggle_boost.call_count==2

def test_wot_launcher_to_client(tmp_path,monkeypatch):
    game=Game("wot",tmp_path)
    s=setup_service(tmp_path,tmp_path/"WorldOfTanks.exe")
    s.games["wot"]=game
    monkeypatch.setattr("modules.game_sessions.psutil.process_iter",lambda _: [process(game.exe,101)])
    s.sync(processes(s.games,s.listed()))
    s.app.toggle_boost.assert_called_once_with(automatic=game.exe)
    s.app.booster.active=True
    s.sync({})
    s.app.toggle_boost.assert_called_with(restore=True)

def test_auto_clip_overlap_and_manual_stop(tmp_path):
    s=setup_service(tmp_path,tmp_path/"Other.exe")
    s.app.settings={"clip_games":["cs2","rust"]}
    replay=s.app.replay
    replay.active=False
    page=s.app.page(3)
    def toggle():
        replay.active=not replay.active
        if replay.active:
            replay.thread=object()
    page.toggle.side_effect=toggle
    s.sync({"pubg":3})
    assert not replay.active
    s.sync({"cs2":1})
    assert replay.active
    s.sync({"cs2":1,"rust":2})
    s.sync({"rust":2})
    assert page.toggle.call_count==1
    s.sync({})
    assert not replay.active
    s.sync({"rust":4})
    toggle()
    s.sync({"rust":4})
    assert not replay.active
    toggle()
    s.sync({})
    assert replay.active


def test_clip_only_exe_no_boost(tmp_path):
    path=tmp_path/"MyGame.exe"
    s=setup_service(tmp_path,path)
    s.app.settings={"clip_exes":[str(path)]}
    s.app.replay.active=False
    s.sync({"exe:"+str(path).casefold():22})
    s.app.page(3).toggle.assert_called_once()
    s.app.toggle_boost.assert_not_called()

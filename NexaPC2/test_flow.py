"""Offline game and navigation checks. No OS hooks, scanning or real game folders."""
from test_service import service

def test_maps_and_report(service,tmp_path):
    from PIL import Image
    from modules.game_profiles import Game
    from modules.cleaner import Report, GROUPS
    service.select(0)
    tools=service.page(0)
    tools.scanned({k: Report(1024) for k in GROUPS})
    service.render()
    assert "КБ" in tools.count.cget("text")
    for i,kind,name in ((4,"cs2","de_dust2"),(5,"wot","01_karelia")):
        game=Game(kind,tmp_path/name)
        service.sessions.games[kind]=game
        service.select(i)
        picker=service.page(i).picker
        folder=game.cache_root
        folder.mkdir(parents=True,exist_ok=True)
        path=folder/(name+(".vpk" if i==4 else ".pkg"))
        path.write_bytes(b"fixture")
        picker.load(folder,{path:7},{"ssd":set(),"all":{name}})
        picker.set_pictures(folder,{name:Image.new("RGB",(110,88),"gray")})
        service.render()
        tile,var,box=picker.items[path]
        assert any(el["pixels"] for el in service.last_frame[1])
        service.command(dict(op="input",id=box.id))
        assert path in picker.selected
        service.page(i).section("monitor")
        service.render()
        service.page(i).section("maps")
        service.render()
        assert path in picker.selected
        assert path.read_bytes()==b"fixture"

def test_no_accumulating_lookups(service):
    pages=service.pages.copy()
    sizes={}
    for i in list(range(7))*20:
        service.select(i)
        service.render()
        current=set(service.actions)
        assert current==sizes.setdefault(i,current)
        assert service.pages==pages
        assert not service.jobs

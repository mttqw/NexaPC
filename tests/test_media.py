import io
import queue
import time
import json
import shutil
import subprocess
import pytest

from modules import clipper as video


@pytest.fixture(scope="module")
def ff(tmp_path_factory):
    folder = tmp_path_factory.mktemp("ffmpeg")
    if video.CACHE.is_file():
        history = []
        video.install(history.append, folder)
        assert history[-1] == 1
    elif (video.BIN / "ffprobe.exe").exists():
        for name in ["ffmpeg.exe", "ffprobe.exe"]:
            shutil.copyfile(video.BIN / name, folder / name)
    else:
        pytest.skip("Для медиа-тестов нужна сборка FFmpeg")
    return folder


def test_failed_download(tmp_path, monkeypatch):
    class BadArchive(io.BytesIO):
        headers = {"Content-Length": "6"}
    monkeypatch.setattr(video.urllib.request, "urlopen", lambda *a, **kw: BadArchive(b"broken"))
    with pytest.raises(ValueError):
        video.install(lambda n: None, tmp_path / "bin", tmp_path / "no-cache")
    assert not (tmp_path / "bin/ffmpeg.exe").exists()


def test_command():
    cmd = video.capture_args("ffmpeg.exe", 44100, 2)
    for arg in ("h264_nvenc", "p4", "pipe:0", "60", "s16le", "aac", "segment"):
        assert arg in cmd
    assert any("ddagrab" in a for a in cmd)
    assert any("scale=1920:1080" in a for a in video.capture_args("ffmpeg.exe", 48000, 2, False))


@pytest.mark.gpu
def test_synthetic_nvenc_with_system_audio_pipe(ff, tmp_path):
    cmd = video.capture_args(ff / "ffmpeg.exe", 48000, 2)
    cmd[cmd.index("-i") + 1] = "color=c=blue:size=1920x1080:rate=60:duration=3,format=bgra"
    # Feed the same D3D11 frame type as desktop duplication without opening a screen.
    cmd[1:1] = ["-init_hw_device", "d3d11va=nexa:0", "-filter_hw_device", "nexa"]
    idx = cmd.index("-c:v")
    cmd[idx:idx] = ["-vf", "hwupload"]
    assert all("ddagrab" not in a for a in cmd)
    result = subprocess.run(cmd, input=bytes(48000 * 4 * 3), cwd=tmp_path, capture_output=True,
                            timeout=40, creationflags=video.FLAGS)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert len(list(tmp_path.glob("*.ts"))) >= 3
    replay = video.Replay(tmp_path, ff)
    replay.ring = tmp_path
    clip = replay.save()
    meta = json.loads(video.execute([str(ff / "ffprobe.exe"), "-v", "error", "-show_streams",
                                    "-of", "json", str(clip)]))["streams"]
    assert meta[0]["width"] == 1920 and meta[0]["height"] == 1080
    assert meta[0]["r_frame_rate"] == "60/1"
    assert [s["codec_name"] for s in meta] == ["h264", "aac"]


@pytest.mark.gpu
def test_live_snapshot_and_stop(ff, tmp_path, monkeypatch):
    # Use the actual recorder and paced PCM pipe, replacing both hardware inputs.
    original = video.capture_args

    def synthetic(*args):
        cmd = original(*args)
        cmd[cmd.index("-i") + 1] = "color=c=navy:size=1920x1080:rate=60,format=nv12"
        cmd.insert(cmd.index("-f"), "-re")
        assert not any("ddagrab" in arg for arg in cmd)
        return cmd

    class Silence:
        frames, rate, channels = 960, 48000, 2
        chunks = queue.Queue()
        feed = video.Loopback.feed
        def close(self):
            pass

    monkeypatch.setattr(video, "capture_args", synthetic)
    monkeypatch.setattr(video, "Loopback", Silence)
    replay = video.Replay(tmp_path, ff)
    errors = []
    replay.start(30, errors.append)
    try:
        deadline = time.monotonic() + 48
        while replay.buffered < 30 and not errors and time.monotonic() < deadline:
            time.sleep(.15)
        assert not errors and replay.buffered == 30, errors
        time.sleep(2.5)
        assert 30 <= len(list(replay.ring.glob("*.ts"))) <= 32
        output = replay.save()
        assert replay.active and not errors
        assert 29.5 < video.duration(output, ff) < 30.9
        assert output.name.endswith(".mp4")
    finally:
        replay.stop()
    assert not replay.active and replay.ring is None
    assert not list(tmp_path.glob(".nexa-*"))


def test_ring_and_trim(ff, tmp_path):
    ring = tmp_path / "ring"
    ring.mkdir()
    video.execute([str(ff / "ffmpeg.exe"), "-v", "error", "-f", "lavfi", "-i",
                   "testsrc2=size=160x90:rate=30:duration=6", "-f", "lavfi", "-i",
                   "sine=frequency=500:duration=6", "-c:v", "libx264", "-preset", "ultrafast",
                   "-g", "30", "-c:a", "aac", "-f", "segment", "-segment_time", "1",
                   "-reset_timestamps", "1", "%010d.ts"], ring)
    replay = video.Replay(tmp_path, ff)
    replay.ring = ring
    replay.seconds = 4
    output = replay.save()
    assert 3.8 < video.duration(output, ff) < 4.3
    clip = video.trim(output, 1, 3, ff)
    assert output.exists() and clip.exists()
    assert 1.8 < video.duration(clip, ff) < 3.2
    with pytest.raises(ValueError):
        video.trim(output, 3, 2, ff)
    assert len(list(ring.glob("*.ts"))) == 6

@pytest.mark.parametrize("profile",video.PROFILES)
def test_replay_modes(profile):
    w,h,fps,rate=video.PROFILES[profile]
    args=video.capture_args("ffmpeg",48000,2,False,profile,True,True)
    assert f"scale_cuda={w}:{h}" in args[args.index("-vf")+1]
    assert "lutrgb=" in args[args.index("-vf")+1]
    assert args[args.index("-r")+1]==args[args.index("-g")+1]==str(fps)
    assert args[args.index("-b:v")+1]==f"{rate}M"


def test_publish_mp4_inherits_library(tmp_path,monkeypatch):
    output=tmp_path/"clip.mp4"
    def encode(args,cwd):
        part=video.Path(args[-1])
        assert part.parent==tmp_path and part!=output
        part.write_bytes(b"ok")
    monkeypatch.setattr(video,"execute",encode)
    assert video.mp4("ffmpeg",[],output).read_bytes()==b"ok"


@pytest.mark.gpu
def test_nvenc_4k120(ff,tmp_path):
    cmd=video.capture_args(ff/"ffmpeg.exe",48000,2,False,"4K / 120 FPS",False,True)
    i=cmd.index("-i")+1
    cmd[i]="color=c=navy:size=1920x1080:rate=120:duration=2,format=nv12,hwupload_cuda,scale_cuda=3840:2160:interp_algo=bilinear"
    subprocess.run(cmd,input=bytes(48000*4*2),cwd=tmp_path,timeout=45,check=True,creationflags=video.FLAGS)
    meta=json.loads(video.execute([str(ff/"ffprobe.exe"),"-v","error","-show_streams","-of","json",
                                   str(tmp_path/"0000000000.ts")]))["streams"][0]
    assert (meta["width"],meta["height"],meta["r_frame_rate"])==(3840,2160,"120/1")

def test_scrgb_highlights_and_neutral_gray(ff):
    import struct
    # Same half-float values as DXGI desktop duplication. Normal white is 3.25.
    values=[0,0.1,0.5,1,2,3.25,5,12]
    data=b"".join(struct.pack("<4e",v,v,v,1) for v in values)*4
    exe=ff/"ffmpeg.exe"
    cmd=video.hdr_source(exe,10,True)
    cmd[4:8]=["-f","rawvideo","-pix_fmt","rgbaf16le","-s","8x4","-i","-"]
    frame=subprocess.run(cmd,input=data,capture_output=True,check=True,timeout=15).stdout
    result=subprocess.run([str(exe),"-v","error","-i","-","-vf",video.hdr_lut(3.25)+",format=rgb24",
                           "-f","rawvideo","-"],input=frame,capture_output=True,check=True,timeout=15)
    red=result.stdout[:24:3]
    assert red==result.stdout[1:24:3]==result.stdout[2:24:3]
    assert all(a<b for a,b in zip(red,red[1:]))
    assert red[-1]<255 and 232<red[5]<245

@pytest.mark.parametrize("profile",video.PROFILES)
@pytest.mark.parametrize("hdr,native",[(True,False),(False,False),(False,True),(True,True)])
def test_amd_no_nvidia_dependency(profile,hdr,native):
    args=video.capture_args("ffmpeg",48000,2,native,profile,hdr,True,"amf")
    assert "h264_amf" in args and "-forced_idr" in args
    assert not any(x in " ".join(args) for x in ("cuda","nvenc","-no-scenecut","-forced-idr"))
    assert "0:a" in args if hdr else "1:a" in args
    assert args[args.index("-g")+1]==str(video.PROFILES[profile][2])

def test_amd_auto_selection(monkeypatch):
    from threading import Event
    from unittest.mock import Mock
    run=Mock(side_effect=[Mock(returncode=1),Mock(returncode=0),Mock(returncode=1)])
    monkeypatch.setattr(video.subprocess,"run",run)
    stop=Event()
    assert video.select_encoder("ffmpeg","auto",video.DEFAULT,stop)=="amf"
    with pytest.raises(RuntimeError,match="Radeon"):
        video.select_encoder("ffmpeg","amf",video.DEFAULT,stop)
    stop.set()
    assert video.select_encoder("ffmpeg","auto",video.DEFAULT,stop) is None
    assert [c.args[0][c.args[0].index("-c:v")+1] for c in run.call_args_list]==["h264_nvenc","h264_amf","h264_amf"]

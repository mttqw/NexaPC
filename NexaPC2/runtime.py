"""Pack the local CPython distribution and the service's run-time dependencies."""
from pathlib import Path
import sys
import sysconfig
import tarfile
BASE=Path(__file__).resolve().parent
skip={"__pycache__","test","tests","site-packages","ensurepip","idlelib","turtledemo","venv","pydoc_data","distutils"}
packages={"psutil","keyboard","pystray","PIL","py7zr","pyppmd","pyaudiowpatch","brotli","backports",
          "bcj","inflate64","texttable","multivolumefile","Cryptodome","six","_portaudiowpatch","_brotli"}
def main():
    with tarfile.open(BASE/"runtime.tar.gz","w:gz",compresslevel=5) as out:
        def add(path,name):
            if path.suffix in (".pyc",".pyo") or path.is_symlink():return
            if path.is_dir():
                for p in path.iterdir():
                    if p.name not in skip:add(p,name+"/"+p.name)
            else: out.add(path,name,recursive=False)
        for path in Path(sys.base_prefix).iterdir():
            if path.name in ("Lib","DLLs","tcl","python.exe","LICENSE.txt") or path.suffix==".dll":
                add(path,path.name)
        for path in Path(sysconfig.get_path("platlib")).iterdir():
            name=path.name.split("-")[0].split(".")[0]
            if name in packages or name.lower() in {"pillow","pycryptodomex","pybcj","pyzstd","backports"}:
                add(path,"Lib/site-packages/"+path.name)
if __name__=="__main__":main()

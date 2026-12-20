"""Offline Windows launcher smoke test. Only a temporary checkout is changed."""
from pathlib import Path
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import zipfile


def wheel(folder, name, version):
    ident = f"{name}-{version}"
    with zipfile.ZipFile(folder/f"{ident}-py3-none-any.whl", "w") as out:
        out.writestr(f"{name}/__init__.py", "")
        out.writestr(f"{ident}.dist-info/METADATA",
                     f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
        out.writestr(f"{ident}.dist-info/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        out.writestr(f"{ident}.dist-info/RECORD", "".join(f"{n},,\n" for n in out.namelist()))


def main():
    source = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(prefix="Runfold test ") as tmp:
        base = Path(tmp)
        backend, frontend = base/"backend", base/"frontend"
        tools = base/"scripts"
        for d in (tools, backend, frontend):
            d.mkdir()
        for name in ("start.ps1","frontend-deps.ps1","ensure-frontend.ps1","_check_backend.py","_check_frontend.cjs"):
            shutil.copy(source/name,tools)
        launcher = "启动_Runfold.bat"
        shutil.copy(source.parent/launcher, base)
        # Verify the real double-click dispatch without opening desktop windows.
        (tools/"runo.ps1").write_text(
            "param([int]$Port,[switch]$Studio,[switch]$NoBrowser)\n"
            "'{0},{1},{2}' -f $Port,$Studio.IsPresent,$NoBrowser.IsPresent | "
            "Add-Content -Encoding Ascii launch.log\n"
        )
        for args in ([], ["studio", "-Port", "19023"], ["desktop"], ["desktop", "-NoBrowser"]):
            subprocess.run(["cmd.exe", "/d", "/c", launcher, *args], cwd=base,
                           stdin=subprocess.DEVNULL, check=True, timeout=15)
        assert (base/"launch.log").read_text().splitlines() == [
            "18766,True,False", "19023,True,False", "18766,False,False", "18766,False,True",
        ]
        shutil.copy(source/"runo.ps1", tools)
        for name in ("watchfiles","av","aioice","fixture"):
            wheel(base, name, "1.0")
        wheel(base, "fixture", "2.0")
        req = backend/"requirements.txt"
        req.write_text("watchfiles\nav\naioice\nfixture==1.0\n")
        # An empty virtualenv and leftover Vite are both common after interrupted setup.
        venv = backend/".venv"
        subprocess.run([sys.executable, "-m", "venv", str(venv)],check=True)
        (frontend/"package.json").write_text(json.dumps({"dependencies":{"fixture":"^1.0.0"}}))
        (frontend/"pnpm-lock.yaml").write_text("lockfileVersion: '9.0'")
        (frontend/"node_modules/vite/bin").mkdir(parents=True)
        (frontend/"node_modules/vite/bin/vite.js").touch()
        (tools/"pnpm.cmd").write_text(
            "@echo off\nif not \"%1\"==\"install\" exit /b 1\n"
            "echo setup>>installs.log\n"
            "if not exist node_modules\\fixture mkdir node_modules\\fixture\n"
            "echo {\"version\":\"1.0.0\"}>node_modules\\fixture\\package.json\n"
            "echo module.exports=1 > node_modules\\fixture\\index.js\n"
            "if not exist node_modules\\typescript\\bin mkdir node_modules\\typescript\\bin\n"
            "echo test > node_modules\\typescript\\bin\\tsc\nexit /b 0\n")
        # The launcher prepends the node directory. Put a local shim beside the
        # fixture package manager so no real install command runs.
        node = shutil.which("node.exe")
        assert node
        shutil.copy(node, tools/"node.exe")
        env = dict(os.environ, PIP_NO_INDEX="1", PIP_FIND_LINKS=base.as_uri(),
                   npm_config_offline="true", PATH=str(tools)+os.pathsep+os.environ["PATH"])
        def setup():
            subprocess.run(["cmd.exe","/d","/c",launcher,"setup"],cwd=base,env=env,
                           stdin=subprocess.DEVNULL,check=True,timeout=90)
        setup()
        setup()
        assert len((frontend/"installs.log").read_text().splitlines())==1
        req.write_text(req.read_text().replace("==1.0", "==2.0"))
        (frontend/"node_modules/fixture/index.js").unlink()
        setup()
        assert len((frontend/"installs.log").read_text().splitlines())==2
        # Metadata survives, but a package file has gone missing.
        pkg = venv/"Lib/site-packages/fixture"
        pkg.rename(pkg.with_name("interrupted_fixture"))
        setup()
        assert (pkg/"__init__.py").is_file()
        subprocess.run([str(venv/"Scripts/python.exe"),"-c",
                        "from importlib.metadata import version; assert version('fixture')=='2.0'"],check=True)
        # Mobile pages come from dist even when the desktop is on Vite.
        (frontend/"src").mkdir()
        (frontend/"public").mkdir()
        (frontend/"index.html").touch()
        (frontend/"tsconfig.json").write_text("{}")
        (frontend/"node_modules/vite/bin/vite.js").write_text(
            "const fs=require('fs'); fs.mkdirSync('dist/assets',{recursive:true});"
            "fs.writeFileSync('dist/index.html','ok'); fs.appendFileSync('builds.log','x')")
        def build(force=False):
            cmd = ["powershell.exe","-NoProfile","-ExecutionPolicy","Bypass","-File",
                   str(tools/"ensure-frontend.ps1"),"-NodeExe",str(tools/"node.exe"),"-Development"]
            if force:
                cmd.append("-Force")
            subprocess.run(cmd, cwd=base, env=env, check=True, timeout=90)
        build()
        build()
        assert (frontend/"builds.log").read_text()=="x"
        os.utime(frontend/"dist/index.html", (1700000000,1700000000))
        (frontend/"src/mobile.ts").touch()
        build()
        assert (frontend/"builds.log").read_text()=="xx"
        (frontend/"dist/stale.txt").write_text("old")
        build(force=True)
        assert (frontend/"builds.log").read_text()=="xxx"
        assert not (frontend/"dist/stale.txt").exists()

        # Explicit "start" retains the dev server restart and cache cleanup.
        def free_port():
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                return s.getsockname()[1]

        bport, fport = free_port(), free_port()
        (tools/"_api_watch.py").write_text(
            "import http.server, json, sys\n"
            "port = int(sys.argv[sys.argv.index('--port') + 1])\n"
            "class H(http.server.BaseHTTPRequestHandler):\n"
            "    def do_GET(self):\n"
            "        body = json.dumps({'engine':'Runfold','port':port,'runo_protocol':1}).encode()\n"
            "        self.send_response(200)\n"
            "        self.send_header('Content-Type', 'application/json')\n"
            "        self.send_header('Content-Length', str(len(body)))\n"
            "        self.end_headers()\n"
            "        self.wfile.write(body)\n"
            "    def log_message(self, *a): pass\n"
            "http.server.HTTPServer(('127.0.0.1', port), H).serve_forever()\n"
        )
        # The assistant starts only the static backend via python -m uvicorn.
        shutil.copy(tools/"_api_watch.py", backend/"uvicorn.py")
        (frontend/"node_modules/vite/bin/vite.js").write_text(
            "const fs = require('fs'), http = require('http');\n"
            "if (process.argv.includes('build')) {\n"
            "  fs.mkdirSync('dist/assets', {recursive: true});\n"
            "  fs.writeFileSync('dist/index.html', 'ok');\n"
            "  fs.appendFileSync('builds.log', 'x');\n"
            "  process.exit(0);\n"
            "}\n"
            "if (!process.argv.includes('--force')) process.exit(2);\n"
            "const port = Number(process.argv[process.argv.indexOf('--port') + 1]);\n"
            "http.createServer((_, res) => {\n"
            "  res.writeHead(200, {'Content-Type': 'text/html; charset=utf-8'});\n"
            "  res.end('/@vite/client');\n"
            "}).listen(port, '127.0.0.1');\n"
        )

        def plant_caches():
            (backend/"app/__pycache__").mkdir(parents=True, exist_ok=True)
            (backend/"app/__pycache__/stale.pyc").write_text("old")
            (frontend/"node_modules/.vite").mkdir(parents=True, exist_ok=True)
            (frontend/"node_modules/.vite/stale.js").write_text("old")
            (frontend/"tsconfig.tsbuildinfo").write_text("{}")
            (frontend/"dist").mkdir(parents=True, exist_ok=True)
            (frontend/"dist/stale.txt").write_text("old")

        def assert_caches_cleared():
            assert not (backend/"app/__pycache__").exists()
            assert not (frontend/"node_modules/.vite").exists()
            assert not (frontend/"tsconfig.tsbuildinfo").exists()
            assert not (frontend/"dist/stale.txt").exists()
            assert (frontend/"dist/index.html").is_file()

        def read_pids():
            b = json.loads((base/f".runfold/backend-{bport}.json").read_text(encoding="utf-8-sig"))["id"]
            f = json.loads((base/f".runfold/frontend-{fport}.json").read_text(encoding="utf-8-sig"))["id"]
            return b, f

        try:
            for mode in ("desktop", "studio"):
                subprocess.run(["cmd.exe","/d","/c",launcher,mode,"-Port",str(bport),"-NoBrowser"],
                               cwd=base,env=env,stdin=subprocess.DEVNULL,check=True,timeout=90)
                state = json.loads((base/f".runfold/backend-{bport}.json").read_text(encoding="utf-8-sig"))
                assert "uvicorn" in state["args"]
                assert not (base/f".runfold/frontend-{fport}.json").exists()
                if mode == "desktop":
                    assistant_pid = state["id"]
                else:
                    assert state["id"] == assistant_pid

            plant_caches()
            subprocess.run(["cmd.exe","/d","/c",launcher,"start","-Port",str(bport),"-FrontendPort",str(fport),"-NoBrowser"],
                           cwd=base,env=env,stdin=subprocess.DEVNULL,check=True,timeout=90)
            assert_caches_cleared()
            first_pids = read_pids()

            plant_caches()
            # Launching either desktop mode must reuse these services in place.
            for mode in ("desktop", "studio"):
                subprocess.run(["cmd.exe","/d","/c",launcher,mode,"-Port",str(bport),"-NoBrowser"],
                               cwd=base,env=env,stdin=subprocess.DEVNULL,check=True,timeout=30)
                assert (frontend/"dist/stale.txt").is_file()
                assert read_pids() == first_pids

            subprocess.run(["cmd.exe","/d","/c",launcher,"start","-Port",str(bport),"-FrontendPort",str(fport),"-NoBrowser"],
                           cwd=base,env=env,stdin=subprocess.DEVNULL,check=True,timeout=90)
            assert_caches_cleared()
            second_pids = read_pids()
            assert second_pids[0] != first_pids[0], "backend did not restart"
            assert second_pids[1] != first_pids[1], "frontend did not restart"
        finally:
            subprocess.run(["cmd.exe","/d","/c",launcher,"stop","-Port",str(bport),"-FrontendPort",str(fport)],
                           cwd=base,env=env,stdin=subprocess.DEVNULL,timeout=60)
        print("Desktop dispatch, service reuse, repair, warm startup, cache clear, restart and mobile build refresh passed")


if __name__ == "__main__":
    main()

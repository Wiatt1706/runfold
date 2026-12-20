"""Internal Windows development worker. Called by start.ps1 from backend/."""
import multiprocessing as mp
import os
import sys
import threading
from pathlib import Path

import uvicorn
from watchfiles import PythonFilter, watch


def serve(stop, port):
    sys.path.insert(0, str(Path.cwd()))
    server = uvicorn.Server(uvicorn.Config("main:app", host="0.0.0.0", port=port))

    def wait_for_stop():
        stop.wait()
        server.should_exit = True

    threading.Thread(target=wait_for_stop, daemon=True).start()
    server.run()


def run(port):
    # A hidden Windows console cannot reliably deliver Uvicorn's CTRL_C_EVENT.
    # Use an event so FastAPI can run its lifespan shutdown before the next bind.
    stop = mp.Event()
    exit_watch = threading.Event()
    # Keep the icon and its WebView alive across API worker reloads.
    with_tray = os.environ.pop("RUNFOLD_SERVICE_TRAY", None) == str(port)

    def start():
        stop.clear()
        worker = mp.Process(target=serve, args=(stop, port), daemon=False)
        worker.start()
        return worker

    def shutdown(worker):
        stop.set()
        worker.join(5)
        if worker.is_alive():
            worker.terminate()
            worker.join()
        worker.close()

    worker = start()
    close_tray = None
    try:
        if with_tray and sys.platform == "win32":
            sys.path.insert(0, str(Path.cwd()))
            from desktop_entry import start_service_tray
            close_tray = start_service_tray(exit_watch.set)
        for changes in watch(Path.cwd(), watch_filter=PythonFilter(), debounce=500, stop_event=exit_watch):
            print("Reloading", [path for _, path in changes], flush=True)
            shutdown(worker)
            worker = start()
    finally:
        if close_tray:
            close_tray()
        shutdown(worker)


if __name__ == "__main__":
    run(int(sys.argv[sys.argv.index("--port") + 1]))

"""Start one production dashboard and open its local URL after a health check."""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener
import webbrowser

from backend.app.backups import inspect
from backend.app.config import PROJECT_ROOT
from backend.app.database import IngestionBusy, ingestion_lock
from backend.app.jobs_api import DATABASE_PATH

URL = "http://127.0.0.1:8000"
LOCAL = build_opener(ProxyHandler({}))


def healthy():
    try:
        with LOCAL.open(URL+"/health",timeout=.5) as response:
            if json.load(response).get("status") != "healthy":
                return False
        with LOCAL.open(URL+"/openapi.json",timeout=2) as response:
            return json.load(response).get("info", {}).get("title") == "JobPilot AI"
    except (OSError, ValueError, URLError):
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scheduler", choices=["off","inapp"])
    parser.add_argument("--no-browser",action="store_true")
    args = parser.parse_args()
    def ready():
        print("JobPilot is ready at "+URL,flush=True)
        if not args.no_browser:
            webbrowser.open(URL)
    if healthy():
        ready()
        return
    if not (PROJECT_ROOT/"frontend/dist/index.html").is_file():
        parser.exit(1,"Build the dashboard first with scripts\\jobpilot.cmd build.\n")
    try:
        inspect(DATABASE_PATH)
        with ingestion_lock(DATABASE_PATH.with_suffix(".launcher.db")):
            if healthy():
                ready()
                return
            logs = PROJECT_ROOT / "logs"
            logs.mkdir(exist_ok=True)
            env = os.environ | {"JOBPILOT_MANAGED_SERVER":"1"}
            if args.scheduler:
                env["JOBPILOT_SCHEDULER"] = args.scheduler
            with (logs/"launcher.log").open("a",encoding="utf-8") as output:
                process = subprocess.Popen([sys.executable,"-m","uvicorn","backend.app.main:app",
                    "--host","127.0.0.1","--port","8000","--no-access-log"],
                    cwd=PROJECT_ROOT,env=env,stdout=output,stderr=output)
                try:
                    deadline = monotonic()+30
                    while process.poll() is None and monotonic()<deadline:
                        if healthy():
                            ready()
                            break
                        sleep(.25)
                    else:
                        raise RuntimeError("Startup failed. Check logs/launcher.log and port 8000.")
                    process.wait()
                finally:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=10)
    except IngestionBusy:
        parser.exit(1,"JobPilot is already starting. Try again when its health check is ready.\n")
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        parser.exit(1,f"{exc}\n")
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()


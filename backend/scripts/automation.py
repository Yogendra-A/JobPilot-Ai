"""Run local JobPilot automation without a browser or Codex."""
import argparse
import asyncio
import json
import os
import subprocess

from backend.app.automation import Automation, Definition
from backend.app.config import PROJECT_ROOT
from backend.app.jobs_api import get_repository
from backend.app.schema_v7 import runs, schedules


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["schedules","history","status","export","discovery","deadlines","followups","weekly","tick","retry","validate","windows-status"])
    parser.add_argument("--bounded", action="store_true")
    parser.add_argument("--id", type=int)
    parser.add_argument("--definition")
    args = parser.parse_args()
    if args.command == "windows-status":
        raise SystemExit(subprocess.call(["schtasks.exe","/Query","/TN","JobPilot-Local-Automation"]))
    if args.command == "validate":
        if not args.definition:
            parser.error("Pass --definition containing JSON.")
        print(Definition.model_validate_json(args.definition).model_dump_json())
        return
    service = Automation(get_repository())
    if args.command in {"schedules","status"}:
        report = service.rows(schedules)
        if args.command == "status":
            report = {"configured_mode":os.getenv("JOBPILOT_SCHEDULER","off"),"in_app_status_url":"/api/automation/status","schedules":report}
    elif args.command == "export":
        rows = service.rows(runs,runs.c.id==args.id)
        if not rows:
            parser.error("Pass --id for an existing run.")
        folder = PROJECT_ROOT / "data/reports"
        if folder.resolve() != PROJECT_ROOT.resolve() / "data/reports":
            parser.error("The reports folder must stay in the workspace.")
        folder.mkdir(parents=True,exist_ok=True)
        target = folder / f"automation-{rows[0]['id']}.md"
        body = "\n".join("    "+line for line in json.dumps(rows[0],ensure_ascii=False,indent=2).splitlines())
        target.write_text("# JobPilot automation report\n\n"+body+"\n",encoding="utf-8")
        print(target.relative_to(PROJECT_ROOT))
        return
    elif args.command == "history":
        report = service.rows(runs,limit=20)
    elif args.command == "tick":
        if os.getenv("JOBPILOT_SCHEDULER") == "inapp":
            parser.error("Use either the in-app scheduler or a task invoking tick.")
        asyncio.run(service.tick())
        return
    elif args.command == "retry":
        rows = service.rows(runs,runs.c.id==args.id)
        if not rows or rows[0]["status"] not in {"failed","partial","degraded","interrupted"}:
            parser.error("Pass --id for an incomplete run.")
        report = asyncio.run(service.run(rows[0]["kind"],"retry",bounded=True))
    else:
        report = asyncio.run(service.run(args.command,bounded=args.bounded))
    print(json.dumps(report,ensure_ascii=True,indent=2))
    if isinstance(report,dict) and report.get("status") in {"failed","interrupted"}:
        raise SystemExit(1)


if __name__ == "__main__":
    main()


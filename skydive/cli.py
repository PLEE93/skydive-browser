"""CLI entrypoint for Skydive Browser Ecosystem."""
from __future__ import annotations

import argparse
import asyncio
import json
import os

from skydive.engine import SkydiveEngine, verify_model_switch
from skydive.server import serve


def main() -> None:
    parser = argparse.ArgumentParser(prog="skydive", description="Skydive Decision-2 Browser Ecosystem")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="Run a multi-step verified browser task")
    p_run.add_argument("task", help="Task description")
    p_run.add_argument("--url", default="", help="Starting URL")
    p_run.add_argument("--model", default="glm-5.3-flash", help="Execution model (default: glm-5.3-flash)")
    p_run.add_argument("--driver", choices=["server", "chrome"], default="server")
    p_run.add_argument("--mode", choices=["safety", "autonomous", "preview"], default="autonomous")
    p_run.add_argument("--max-steps", type=int, default=12)

    p_sw = sub.add_parser("switch-test", help="Prove live model switching on the same task")
    p_sw.add_argument("task")
    p_sw.add_argument("--url", required=True)
    p_sw.add_argument("--model-a", default="glm-5.3-flash")
    p_sw.add_argument("--model-b", default="glm-5.4")

    p_srv = sub.add_parser("server", help="Start local Chrome Extension + Side Panel bridge (127.0.0.1:8765)")
    p_srv.add_argument("--port", type=int, default=int(os.getenv("SKYDIVE_BRIDGE_PORT", "8765")))

    sub.add_parser("mcp", help="Run standard stdio MCP server")

    args = parser.parse_args()
    if args.cmd == "run":
        eng = SkydiveEngine(execution_model=args.model, driver_type=args.driver, mode=args.mode)
        try:
            res = eng.run(task=args.task, start_url=args.url or None, max_steps=args.max_steps)
            print(json.dumps(res, indent=2, default=str))
        finally:
            eng.close()
    elif args.cmd == "switch-test":
        res = verify_model_switch(args.task, args.url, model_a=args.model_a, model_b=args.model_b)
        print(json.dumps(res, indent=2, default=str))
    elif args.cmd == "server":
        serve(host="127.0.0.1", port=args.port)
    elif args.cmd == "mcp":
        from skydive.mcp_server import run_mcp_stdio
        asyncio.run(run_mcp_stdio())


if __name__ == "__main__":
    main()

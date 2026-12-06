import asyncio
import json
import sys

import uvicorn

from app.core.ipc import dispatch_ipc_request
from app.main import app


if __name__ == "__main__":
    if "--ipc" in sys.argv[1:]:
        print(json.dumps({"type": "ready"}), flush=True)
        for line in sys.stdin:
            try:
                message = json.loads(line)
                response = asyncio.run(dispatch_ipc_request(message))
            except Exception as exc:
                print(f"IPC request failed: {exc}", file=sys.stderr, flush=True)
                response = {
                    "id": None,
                    "status": 500,
                    "headers": [("content-type", "application/json")],
                    "body_base64": "",
                }
            print(json.dumps(response, separators=(",", ":")), flush=True)
    else:
        uvicorn.run(app, host="127.0.0.1", port=5174, log_level="warning")
"""python -m annotate: serve on $HOST:$PORT (default 0.0.0.0:8080), as the
lab-tools runner expects. Set HOST=127.0.0.1 to keep a local run off the network."""

import os

import uvicorn

uvicorn.run("annotate.main:app", host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8080")), log_level="warning")

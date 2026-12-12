"""python -m compensation: serve on 0.0.0.0:$PORT, as the lab-tools runner expects."""

import os

import uvicorn

# Access logging stays off: request lines are not needed, and nothing about who
# was paid should reach the container's log.
uvicorn.run("compensation.main:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8080")), log_level="warning")

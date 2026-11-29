"""Cloud Run entry point.

At startup, clone the configured skills repository and copy its contents into
the Cloud Storage volume mounted at SKILLS_MOUNT_PATH (default: /mnt/gcs).
The GitHub token is supplied to the container through Secret Manager.
"""
from __future__ import annotations

import os
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path
from flask import Flask, jsonify

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("mosaic-backend")

app = Flask(__name__)
MOUNT_PATH = Path(os.getenv("SKILLS_MOUNT_PATH", "/mnt/gcs"))
REPO_URL = os.environ.get("SKILLS_REPO_URL", "").strip()


def sync_skills() -> None:
    """Clone the skills repository and copy its working tree to the GCS mount."""
    if not REPO_URL:
        raise RuntimeError("SKILLS_REPO_URL is not configured")

    token = os.environ.get("GITHUB_TOKEN", "")
    if not token:
        raise RuntimeError("GITHUB_TOKEN is not configured")

    MOUNT_PATH.mkdir(parents=True, exist_ok=True)

    # Keep the token out of the clone URL and avoid printing it in logs.
    with tempfile.TemporaryDirectory(prefix="skills-") as temp_dir:
        temp_path = Path(temp_dir)
        askpass = temp_path / "git-askpass.sh"
        askpass.write_text(
            '#!/bin/sh\n'
            'case "$1" in\n'
            '  *Username*) printf "%s\\n" "x-access-token" ;;\n'
            '  *Password*) printf "%s\\n" "$GITHUB_TOKEN" ;;\n'
            '  *) exit 1 ;;\n'
            'esac\n',
            encoding="utf-8",
        )
        askpass.chmod(0o700)

        env = os.environ.copy()
        env["GIT_ASKPASS"] = str(askpass)
        env["GIT_TERMINAL_PROMPT"] = "0"

        checkout = temp_path / "checkout"
        subprocess.run(
            ["git", "clone", "--depth", "1", REPO_URL, str(checkout)],
            check=True,
            env=env,
            capture_output=True,
            text=True,
        )

        for item in checkout.iterdir():
            if item.name == ".git":
                continue
            destination = MOUNT_PATH / item.name
            if item.is_dir():
                shutil.copytree(item, destination, dirs_exist_ok=True)
            else:
                shutil.copy2(item, destination)

    logger.info("Skills repository copied to %s", MOUNT_PATH)


@app.get("/")
def index():
    return jsonify(
        service="mosaic-backend",
        status="running",
        skills_mount=str(MOUNT_PATH),
    )


@app.get("/healthz")
def healthz():
    return jsonify(status="ok"), 200


if __name__ == "__main__":
    # Fail startup if the skills repository cannot be fetched or the bucket
    # volume is not writable. Cloud Run will then restart/report the revision.
    sync_skills()
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8080")))

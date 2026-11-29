#!/usr/bin/python3
"""Chrome's stdio host. The Qt app owns network and translation jobs."""

import base64
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys

from mangat_store import HOST, enqueue


RUNTIME = Path(__file__).resolve().parents[1]


def origin():
    manifest = json.loads((RUNTIME / "mangat_extension/manifest.json").read_text())
    prefix = hashlib.sha256(base64.b64decode(manifest["key"])).hexdigest()[:32]
    return "chrome-extension://" + prefix.translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop")) + "/"


def install():
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    target = config / "google-chrome/NativeMessagingHosts" / (HOST + ".json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({
        "name": HOST, "description": "MangaT local library", "type": "stdio",
        "allowed_origins": [origin()], "path": str(Path(__file__).resolve()),
    }, indent=2) + "\n")
    print(target)
    print(origin())


def handle(caller):
    if caller != origin():
        raise ValueError("Tiện ích Chrome không được đăng ký.")
    header = sys.stdin.buffer.read(4)
    if len(header) != 4:
        raise ValueError("Không nhận được yêu cầu từ Chrome.")
    length, = struct.unpack("=I", header)
    if not 0 < length <= 65536:
        raise ValueError("Yêu cầu vượt giới hạn kích thước.")
    request = json.loads(sys.stdin.buffer.read(length))
    if request.get("kind") not in ("title", "chapter", "pair"):
        raise ValueError("Chỉ nhận link truyện hoặc chapter MangaDex.")
    python = RUNTIME / ".venv/bin/python"
    if not python.is_file():
        raise ValueError("MangaT chưa có môi trường Python.")
    enqueue(request["kind"], request.get("id"), request.get("role"), request.get("metadata"))
    with open(os.devnull, "wb") as output:
        subprocess.Popen([str(python), "-m", "desktop_qt_ui.main"], cwd=RUNTIME,
                         stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                         start_new_session=True)
    return {"ok": True}


if __name__ == "__main__":
    if sys.argv[1:] == ["--register-chrome"]:
        install()
    else:
        try:
            reply = handle(sys.argv[1] if len(sys.argv) > 1 else "")
        except (ValueError, OSError, TypeError, AttributeError) as error:
            reply = {"ok": False, "error": str(error)}
        payload = json.dumps(reply).encode()
        sys.stdout.buffer.write(struct.pack("=I", len(payload)) + payload)

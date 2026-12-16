"""Run this next to script.py before uploading a new release.

Usage:  python make_release.py "What changed in this version"
It writes version.json (version, checksum, notes). Upload script.py AND version.json together.
"""
import hashlib
import json
import os
import re
import sys

here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "script.py"), "rb") as f:
    data = f.read().replace(b"\r\n", b"\n")

match = re.search(rb'APP_VERSION\s*=\s*"([0-9]+(?:\.[0-9]+)*)"', data)
if not match:
    sys.exit("Could not find APP_VERSION in script.py")

info = {
    "version": match.group(1).decode(),
    "sha256": hashlib.sha256(data).hexdigest(),
    "notes": sys.argv[1] if len(sys.argv) > 1 else "",
}
with open(os.path.join(here, "version.json"), "w", encoding="utf-8") as f:
    json.dump(info, f, indent=2)
print("Wrote version.json for version", info["version"])
print("Now upload script.py and version.json to GitHub.")

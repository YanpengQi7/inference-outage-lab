"""What a new result file says about how it was made: versions, settings, machine. The lab scripts put this in its first line.

Files made before this existed do not have these fields, so read them with .get(). Never writes host names or full paths.
"""
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))


def output(*cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def versions(program, *packages):
    """Ask the Python that is installed next to a program. A version that cannot be found is null."""
    python = os.path.join(os.path.dirname(os.path.realpath(shutil.which(program) or program)), "python")
    code = ("import json, sys\nfrom importlib.metadata import version, PackageNotFoundError\nout = {}\n"
            "for p in sys.argv[1:]:\n    try: out[p] = version(p)\n    except PackageNotFoundError: out[p] = None\n"
            "print(json.dumps(out))")
    return json.loads(output(python, "-c", code, *packages) or json.dumps(dict.fromkeys(packages)))


def gateway(path):
    """The file name, a checksum, and the router settings. The rest of the file may hold keys, so it is left out."""
    text = open(path).read()
    found = re.search(r"^router_settings:.*(?:\n[ \t]+.*)*", text, re.M)
    settings = re.sub(r"(?i)(\w*(?:key|password|secret|token)\w*\s*:\s*)[^,}\s]+", r"\1hidden", found[0]) if found else None
    return {"file": os.path.basename(path), "sha256": hashlib.sha256(text.encode()).hexdigest(), "settings": settings}


def chip():
    try:
        with open("/proc/cpuinfo") as f:  # Linux
            found = re.search(r"^model name\s*:\s*(.+)$", f.read(), re.M)
        return found[1].strip() if found else None
    except OSError:
        return output("sysctl", "-n", "machdep.cpu.brand_string")  # macOS


def machine():
    return {"system": platform.system(), "release": platform.release(), "arch": platform.machine(), "chip": chip(),
            "gpu": output("nvidia-smi", "--query-gpu=name", "--format=csv,noheader")}


def lab_commit():
    return output("git", "-C", HERE, "describe", "--always", "--dirty")


def add(path, **facts):
    """Add facts to the first line of a finished result file. The rows stay as they are."""
    with open(path) as f:
        header, rows = json.loads(f.readline()), f.read()
    with open(path + ".tmp", "w") as f:
        f.write(json.dumps({**header, **facts}) + "\n" + rows)
    os.replace(path + ".tmp", path)


def started(path):
    """When the load began, on the clock that "sent" counts from."""
    with open(path) as f:
        return json.loads(f.readline())["started"]

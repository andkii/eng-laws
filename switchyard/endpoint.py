"""The endpoint file: `<state_dir>/endpoint`, `{"url": ..., "token": ...}`, mode 0600 (design section 9.6).

`serve` keeps its stable token here and reuses it on every start (section 9.2); `switchyard mcp` finds the
running server through it. To rotate the token, stop `serve` and delete the file.
"""
import json
import os
import secrets

NAME = "endpoint"


def path(state_dir):
    return os.path.join(state_dir, NAME)


def read(state_dir):
    """The file's {url, token}, or None when it is missing or does not hold both as strings."""
    try:
        with open(path(state_dir), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if isinstance(data, dict) and all(isinstance(data.get(k), str) and data[k] for k in ("url", "token")):
        return data
    return None


def token(state_dir):
    """The token kept in the file, else a new one."""
    kept = read(state_dir)
    return kept["token"] if kept else secrets.token_urlsafe(32)


def write(state_dir, url, token_value):
    """Replace the file atomically; at no moment can another user read it."""
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    target = path(state_dir)
    temp = f"{target}.{os.getpid()}.tmp"
    fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"url": url, "token": token_value}, f)
        os.replace(temp, target)
    except BaseException:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass
        raise

"""`switchyard service install`: write a systemd user unit; run nothing (design section 9.6)."""
import os
import shutil
import sys

UNIT_DIR = "~/.config/systemd/user"
ENV_FILE = "~/.config/switchyard/env"


def systemd_is_init(comm_path="/proc/1/comm"):
    try:
        with open(comm_path, encoding="utf-8") as f:
            return f.read().strip() == "systemd"
    except OSError:
        return False


PACKAGE_PARENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def command():
    """The installed `switchyard` command, else this Python running the package (from a checkout, which then
    needs PYTHONPATH in the unit: systemd starts it in / with none)."""
    found = shutil.which("switchyard")
    return [found] if found else [sys.executable, "-m", "switchyard"]


def quoted(value):
    """One systemd item: double-quoted, C-style escapes, % doubled (systemd.syntax "Quoting", systemd.unit
    "Specifiers"). WSL's PATH holds Windows directories with spaces."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'


def unit_text(config_path, path_env):
    argv = command()
    exec_start = " ".join(quoted(a) for a in argv + ["serve", "--config", config_path])
    pythonpath = "" if len(argv) == 1 else f"Environment={quoted('PYTHONPATH=' + PACKAGE_PARENT)}\n"
    return f"""[Unit]
Description=Switchyard dashboard (127.0.0.1 only)

[Service]
ExecStart={exec_start}
Restart=on-failure
# The user manager's own PATH usually lacks ~/.local/bin, where claude and switchyard often live.
Environment={quoted("PATH=" + path_env)}
{pythonpath}# Tracker adapter variables (Plane: PLANE_API_KEY, PLANE_BASE_URL, PLANE_WORKSPACE_SLUG); keep it mode 0600.
EnvironmentFile=-{os.path.expanduser(ENV_FILE)}

[Install]
WantedBy=default.target
"""


def install(config_path, comm_path="/proc/1/comm"):
    if not systemd_is_init(comm_path):
        print("switchyard service: systemd is not PID 1 on this host, so a user service cannot run. On WSL, add\n"
              "  [boot]\n  systemd=true\nto /etc/wsl.conf and restart WSL (`wsl --shutdown`), or run `switchyard serve` in a terminal.\n"
              "Nothing written.", file=sys.stderr)
        return 1
    config_path = os.path.abspath(os.path.expanduser(config_path))
    unit = os.path.join(os.path.expanduser(UNIT_DIR), "switchyard.service")
    os.makedirs(os.path.dirname(unit), exist_ok=True)
    try:
        with open(unit, "x", encoding="utf-8") as f:
            f.write(unit_text(config_path, os.environ.get("PATH", "")))
    except FileExistsError:
        print(f"switchyard service: {unit} exists; not overwritten. Delete it to write a new one.", file=sys.stderr)
        return 1
    print(f"Wrote {unit}. To start it now and at login:\n"
          "  systemctl --user daemon-reload\n"
          "  systemctl --user enable --now switchyard\n"
          "  journalctl --user -u switchyard     # its output, including the URL to open once\n"
          "To keep it running while you are logged out:\n"
          "  loginctl enable-linger\n"
          f"Tracker variables go in {os.path.expanduser(ENV_FILE)} (KEY=value lines, chmod 600).")
    return 0

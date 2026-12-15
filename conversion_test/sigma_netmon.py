"""Network activity monitor for conversion runs.

This module is loaded on interpreter start-up via a ``.pth`` file in the virtual environment of a
plugin test, but only does something if the environment variable ``SIGMA_NETMON_LOG`` is set. It
registers a Python audit hook (PEP 578) that logs network related events together with the
``sigma.*`` modules in the call stack, which allows to attribute network activity to pySigma itself
or to a plugin. Native code that bypasses Python's socket module is covered by strace in the test
runner.
"""

import json
import os
import sys
import threading

_LOG = os.environ.get("SIGMA_NETMON_LOG")

_EVENTS = {
    "socket.connect",
    "socket.sendto",
    "socket.sendmsg",
    "socket.getaddrinfo",
    "socket.gethostbyname",
    "socket.gethostbyname_ex",
    "socket.gethostbyaddr",
    "urllib.Request",
    "http.client.connect",
    "ftplib.connect",
    "smtplib.connect",
    "imaplib.open",
    "poplib.connect",
    "telnetlib.Telnet.open",
    "webbrowser.open",
    "subprocess.Popen",
    "os.system",
}

_guard = threading.local()


def _stack_modules():
    modules = []
    frame = sys._getframe(2)
    while frame is not None:
        name = frame.f_globals.get("__name__", "")
        if (
            isinstance(name, str)
            and name.startswith("sigma")
            and name != __name__
            and name not in modules
        ):
            modules.append(name)
        frame = frame.f_back
    return modules


def _describe(event, args):
    if event in ("socket.connect", "socket.sendto"):
        address = args[1]
        if not isinstance(address, tuple):  # AF_UNIX and other non-IP sockets
            return None
        return {"host": str(address[0]), "port": address[1] if len(address) > 1 else None}
    if event == "socket.sendmsg":
        address = args[1] if len(args) > 1 else None
        if not isinstance(address, tuple):
            return None
        return {"host": str(address[0]), "port": address[1] if len(address) > 1 else None}
    if event == "socket.getaddrinfo":
        return {"host": str(args[0]), "port": args[1]}
    if event.startswith("socket.gethostby"):
        return {"host": str(args[0])}
    if event == "urllib.Request":
        return {"url": str(args[0])}
    if event in ("http.client.connect", "ftplib.connect", "smtplib.connect", "poplib.connect", "imaplib.open", "telnetlib.Telnet.open"):
        return {"host": str(args[1]), "port": args[2]}
    if event == "webbrowser.open":
        return {"url": str(args[0])}
    if event == "subprocess.Popen":
        return {"command": [str(a) for a in (args[1] or [])][:20]}
    if event == "os.system":
        return {"command": str(args[0])[:500]}
    return {"args": repr(args)[:500]}


def _hook(event, args):
    if event not in _EVENTS or getattr(_guard, "active", False):
        return
    _guard.active = True
    try:
        details = _describe(event, args)
        if details is None:
            return
        record = {"event": event, **details, "modules": _stack_modules()}
        with open(_LOG, "at", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")
    except Exception:
        pass
    finally:
        _guard.active = False


if _LOG:
    sys.addaudithook(_hook)

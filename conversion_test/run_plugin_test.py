#!/usr/bin/env python3
"""Conversion test of a single plugin from the pySigma plugin directory.

For the given plugin a fresh virtual environment with Sigma CLI is created and the plugin is
installed with ``sigma plugin install`` from the local plugin directory file. Afterwards all
backends (targets) and processing pipelines provided by the plugin are combined and the Sigma rule
inputs are converted with each combination using ``sigma convert --skip-unsupported``.

For each conversion it is checked that:

* Sigma CLI exits without error,
* some output is produced, either on standard output or as file(s) in the working directory,
* no network communication takes place (strace on syscall level plus a Python audit hook).

The results are written as JSON file that is consumed by ``generate_report.py``. Only the Python
standard library is used, the script is run with the system Python interpreter.
"""

import argparse
import datetime
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import venv

HERE = pathlib.Path(__file__).resolve().parent
LOOPBACK_ADDRESSES = re.compile(r"^(127\.|::1$|::ffff:127\.|0\.0\.0\.0$|localhost$)")


def log(message: str) -> None:
    print(f"[{datetime.datetime.now():%H:%M:%S}] {message}", flush=True)


def run(cmd, log_path: pathlib.Path, env, cwd=None, timeout=None) -> int:
    """Run command, write combined output to log file and return exit code."""
    with open(log_path, "wb") as f:
        try:
            result = subprocess.run(
                cmd, stdout=f, stderr=subprocess.STDOUT, env=env, cwd=cwd, timeout=timeout
            )
            return result.returncode
        except subprocess.TimeoutExpired:
            f.write(b"\n*** Timeout ***\n")
            return -1


def tail(path: pathlib.Path, lines: int = 15) -> str:
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return ""
    return "\n".join(content[-lines:])


def truncate(path: pathlib.Path, limit: int = 1024 * 1024) -> None:
    """Shorten log file to its beginning and end if it is larger than limit bytes."""
    if not path.exists() or path.stat().st_size <= limit:
        return
    size = path.stat().st_size
    with open(path, "rb") as f:
        head = f.read(limit // 2)
        f.seek(-(limit // 2), os.SEEK_END)
        end = f.read()
    path.write_bytes(head + f"\n\n[... {size - limit} bytes truncated ...]\n\n".encode() + end)


def load_backend_options(path, plugin_id: str) -> list:
    """Return the backend option entries of a plugin from the backend options file."""
    if not path or not pathlib.Path(path).exists():
        return []
    with open(path, "rt", encoding="utf-8") as f:
        return json.load(f).get(plugin_id, [])


def backend_options_for(entries: list, target: str, pipeline) -> dict:
    """Merge the options of all entries matching target and pipeline (omitted keys match all)."""
    options = {}
    for entry in entries:
        if "target" in entry and entry["target"] != target:
            continue
        if "pipeline" in entry and entry["pipeline"] != pipeline:
            continue
        options.update(entry.get("options", {}))
    return options


def count_rules(inputs) -> set:
    rules = set()
    for path in inputs:
        path = pathlib.Path(path).resolve()
        if path.is_dir():
            rules.update(str(p) for p in path.rglob("*.yml"))
        elif path.is_file():
            rules.add(str(path))
    return rules


def warm_up(rules: set) -> None:
    """Read all rule files once, so the first conversion isn't slowed down by a cold file cache."""
    for rule in rules:
        try:
            pathlib.Path(rule).read_bytes()
        except OSError:
            pass


def parse_ignored_errors(stderr_path: pathlib.Path, rules: set):
    """Parse the 'Ignored errors' section printed by sigma convert --skip-unsupported. Returns
    the set of rule files that failed and a dict of error message -> count."""
    failed = set()
    messages = {}
    in_section = False
    for line in stderr_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip() == "Ignored errors:":
            in_section = True
            continue
        if not in_section or not line.strip():
            continue
        match = re.match(r"^(.+?\.ya?ml)(?::\d+)?: (.*)$", line)
        if match is None:
            continue
        source, message = match.groups()
        if source in rules:
            failed.add(source)
        # Normalize message: remove paths, so identical error types can be aggregated
        message = re.sub(r"\s+in /\S+$", "", message)
        message = re.sub(r"'[^']*'", "'…'", message)[:200]
        messages[message] = messages.get(message, 0) + 1
    return failed, messages


def parse_strace(strace_path: pathlib.Path):
    """Return set of non-loopback (address, port) tuples from strace log."""
    destinations = set()
    if not strace_path.exists():
        return destinations
    v4 = re.compile(r'sa_family=AF_INET, sin_port=htons\((\d+)\), sin_addr=inet_addr\("([^"]+)"\)')
    v6 = re.compile(r'sa_family=AF_INET6, sin6_port=htons\((\d+)\).*?inet_pton\(AF_INET6, "([^"]+)"')
    for line in strace_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not re.search(r"\b(connect|sendto|sendmsg)\(", line):
            continue
        for regex in (v4, v6):
            for port, address in regex.findall(line):
                if not LOOPBACK_ADDRESSES.match(address):
                    destinations.add(f"{address}:{port}")
    return destinations


def parse_netmon(netmon_path: pathlib.Path):
    """Return list of distinct network events logged by the audit hook."""
    events = {}
    if not netmon_path.exists():
        return []
    for line in netmon_path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        host = str(record.get("host", ""))
        if host and LOOPBACK_ADDRESSES.match(host):
            continue
        if record["event"] in ("subprocess.Popen", "os.system"):
            target = " ".join(record.get("command", [])) if isinstance(record.get("command"), list) else record.get("command")
        else:
            target = record.get("url") or f"{host}:{record.get('port')}"
        key = (record["event"], target)
        if key not in events:
            events[key] = {
                "event": record["event"],
                "target": target,
                "modules": record.get("modules", [])[:5],
            }
    return list(events.values())


class PluginTest:
    def __init__(self, args):
        self.args = args
        with open(args.directory, "rt", encoding="utf-8") as f:
            directory = json.load(f)["plugins"]
        matches = [
            (uuid, plugin)
            for uuid, plugin in directory.items()
            if args.plugin in (uuid, plugin["id"])
        ]
        if len(matches) != 1:
            sys.exit(f"Plugin {args.plugin} not found in plugin directory")
        self.uuid, self.plugin = matches[0]
        self.work = pathlib.Path(args.work_dir).resolve() / self.plugin["id"]
        self.logs = pathlib.Path(args.results_dir).resolve() / self.plugin["id"]
        self.inputs = [str(pathlib.Path(i).resolve()) for i in args.rules]
        self.result = {
            "uuid": self.uuid,
            "id": self.plugin["id"],
            "type": self.plugin["type"],
            "state": self.plugin["state"],
            "package": self.plugin["package"],
            "started": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "inputs": args.rules,
            "install": {},
            "combinations": [],
        }

    @property
    def venv_bin(self) -> pathlib.Path:
        return self.work / "venv" / ("Scripts" if os.name == "nt" else "bin")

    def environment(self, **extra) -> dict:
        """Environment with an own home directory, so caches of previous runs are not used."""
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("PYTHON", "VIRTUAL_ENV")) and k != "SIGMA_NETMON_LOG"
        }
        home = self.work / "home"
        env.update(
            HOME=str(home),
            XDG_CACHE_HOME=str(home / ".cache"),
            XDG_CONFIG_HOME=str(home / ".config"),
            PIP_DISABLE_PIP_VERSION_CHECK="1",
            VIRTUAL_ENV=str(self.work / "venv"),
            PATH=str(self.venv_bin) + os.pathsep + env.get("PATH", ""),
            NO_COLOR="1",
        )
        env.update(extra)
        return env

    def save(self) -> None:
        self.result["finished"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        results_file = pathlib.Path(self.args.results_dir) / f"{self.plugin['id']}.json"
        results_file.write_text(json.dumps(self.result, indent=2), encoding="utf-8")
        log(f"Results written to {results_file}")

    def setup(self) -> bool:
        if self.work.exists():
            shutil.rmtree(self.work)
        if self.logs.exists():
            shutil.rmtree(self.logs)
        (self.work / "home").mkdir(parents=True)
        self.logs.mkdir(parents=True)
        env = self.environment()
        python = str(self.venv_bin / "python")

        log(f"Creating fresh virtual environment in {self.work / 'venv'}")
        venv.EnvBuilder(with_pip=True, clear=True).create(self.work / "venv")

        log(f"Installing {self.args.sigma_cli}")
        rc = run(
            [python, "-m", "pip", "install", "--no-cache-dir", self.args.sigma_cli],
            self.logs / "install-sigma-cli.log",
            env,
        )
        if rc != 0:
            self.result["install"] = {"status": "sigma-cli-failed", "log": tail(self.logs / "install-sigma-cli.log")}
            return False

        log(f"Installing plugin {self.plugin['id']} ({self.uuid}) with sigma plugin install")
        rc = run(
            [python, "-I", str(HERE / "venv_helper.py"), "install", str(pathlib.Path(self.args.directory).resolve()), self.uuid],
            self.logs / "install-plugin.log",
            env,
            cwd=self.work,
        )
        install_log = tail(self.logs / "install-plugin.log", 25)
        if rc != 0:
            status = "incompatible" if "not compatible" in install_log else "install-failed"
            self.result["install"] = {"status": status, "log": install_log}
            return False

        log("Discovering installed backends and pipelines")
        discovery_file = self.logs / "discovery.json"
        rc = run(
            [python, "-I", str(HERE / "venv_helper.py"), "discover", str(discovery_file)],
            self.logs / "discover.log",
            env,
            cwd=self.work,
        )
        if rc != 0:
            self.result["install"] = {"status": "import-failed", "log": tail(self.logs / "discover.log", 25)}
            return False
        discovery = json.loads(discovery_file.read_text(encoding="utf-8"))
        self.discovery = discovery
        packages = discovery["packages"]
        self.result["install"] = {
            "status": "ok",
            "log": install_log,
            "sigma-cli": packages.get("sigma-cli"),
            "pysigma": packages.get("pysigma"),
            "plugin-version": self.plugin_version(packages),
            "targets": discovery["targets"],
            "pipelines": discovery["pipelines"],
        }
        return True

    def plugin_version(self, packages):
        package = self.plugin["package"]
        if package.startswith("git+"):
            name = package.rstrip("/").split("/")[-1].removesuffix(".git").split("@")[0]
        else:
            name = re.split(r"[<>=~!\[ ]", package)[0]
        normalized = re.sub(r"[-_.]+", "-", name).lower()
        for pkg, version in packages.items():
            if re.sub(r"[-_.]+", "-", pkg) == normalized:
                return version
        return None

    def combinations(self):
        targets = self.discovery["targets"]
        pipelines = self.discovery["pipelines"]
        combos = []
        for target, info in sorted(targets.items()):
            # Pipelines the backend already applies as backend processing pipeline are not passed
            # again with -p, as they would be applied twice.
            backend_pipelines = set(info.get("backend_pipelines", []))
            if backend_pipelines:
                log(f"Target {target} applies {', '.join(sorted(backend_pipelines))} itself, not passed with -p")
            usable = [
                p
                for p, pinfo in sorted(pipelines.items())
                if (not pinfo["allowed_backends"] or target in pinfo["allowed_backends"])
                and p not in backend_pipelines
            ]
            if not info["requires_pipeline"]:
                combos.append({"target": target, "pipeline": None})
            elif not usable:
                combos.append({"target": target, "pipeline": None, "without_pipeline": True})
            for p in usable:
                combos.append({"target": target, "pipeline": p})

        if not targets and pipelines:
            # Pipeline-only plugin: use pySigma's built-in test backend as neutral target.
            log("Pipeline-only plugin: using pySigma test backend as conversion target")
            test_target = self.test_backend_target()
            if test_target is None:
                return []
            for p in sorted(pipelines):
                combos.append({"target": test_target, "pipeline": p, "disable_pipeline_check": True, "test_backend": True})
        option_entries = load_backend_options(self.args.backend_options, self.plugin["id"])
        for combo in combos:
            options = backend_options_for(option_entries, combo["target"], combo["pipeline"])
            if options:
                combo["backend_options"] = options
        return combos

    def test_backend_target(self):
        """Register pySigma's built-in test backend as conversion target and return its identifier.
        It is used as target for pipeline-only plugins and for the baseline conversion."""
        if hasattr(self, "_test_target"):
            return self._test_target
        env = self.environment()
        python = str(self.venv_bin / "python")
        run(
            [python, "-I", str(HERE / "venv_helper.py"), "install-test-backend"],
            self.logs / "install-test-backend.log",
            env,
        )
        # Sigma CLI derives the target identifier from the backend class, so look it up.
        discovery_file = self.logs / "discovery-test-backend.json"
        run(
            [python, "-I", str(HERE / "venv_helper.py"), "discover", str(discovery_file)],
            self.logs / "discover-test-backend.log",
            env,
        )
        try:
            test_targets = json.loads(discovery_file.read_text(encoding="utf-8"))["targets"]
        except (FileNotFoundError, json.JSONDecodeError):
            test_targets = {}
        self._test_target = next(
            (t for t, info in test_targets.items() if info["module"].startswith("sigma.backends.test")),
            None,
        )
        if self._test_target is None:
            log("Test backend could not be registered")
        return self._test_target

    def baseline(self) -> dict:
        """Convert the rules with pySigma's test backend in the same environment. The duration of
        this conversion is the reference for the performance rating of the plugin's conversions,
        which makes it independent from the speed of the machine."""
        target = self.test_backend_target()
        if target is None:
            return {"status": "unavailable", "duration": None}
        log("Baseline conversion with pySigma test backend")
        result = self.convert({"target": target, "pipeline": None}, name="baseline")
        return {"status": result["status"], "duration": result["duration"] if result["status"] == "ok" else None}

    def install_netmon(self) -> None:
        site_packages = subprocess.check_output(
            [str(self.venv_bin / "python"), "-I", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
            text=True,
        ).strip()
        shutil.copy(HERE / "sigma_netmon.py", pathlib.Path(site_packages) / "sigma_netmon.py")
        (pathlib.Path(site_packages) / "zz_sigma_netmon.pth").write_text("import sigma_netmon\n", encoding="utf-8")

    def convert(self, combo, name=None) -> dict:
        name = name or combo["target"] + ("+" + combo["pipeline"] if combo["pipeline"] else "")
        safe_name = re.sub(r"[^A-Za-z0-9_.+-]", "_", name)
        cwd = self.work / "runs" / safe_name
        cwd.mkdir(parents=True)
        stdout_path = self.logs / f"{safe_name}.stdout"
        stderr_path = self.logs / f"{safe_name}.stderr"
        strace_path = self.logs / f"{safe_name}.strace"
        netmon_path = self.logs / f"{safe_name}.netmon.jsonl"

        cmd = [str(self.venv_bin / "sigma"), "convert", "-t", combo["target"], "--skip-unsupported"]
        if combo["pipeline"]:
            cmd += ["-p", combo["pipeline"]]
        if combo.get("without_pipeline"):
            cmd.append("--without-pipeline")
        for key, value in combo.get("backend_options", {}).items():
            cmd += ["-O", f"{key}={value}"]
        if combo.get("disable_pipeline_check"):
            cmd.append("--disable-pipeline-check")
        cmd += self.inputs
        if self.strace:
            cmd = [self.strace, "-f", "-qq", "-e", "trace=connect,sendto,sendmsg", "-e", "signal=none", "-o", str(strace_path)] + cmd

        log(f"Converting with {name}")
        env = self.environment(SIGMA_NETMON_LOG=str(netmon_path))
        start = time.monotonic()
        with open(stdout_path, "wb") as out, open(stderr_path, "wb") as err:
            try:
                rc = subprocess.run(cmd, stdout=out, stderr=err, cwd=cwd, env=env, timeout=self.args.timeout).returncode
            except subprocess.TimeoutExpired:
                rc = None
        duration = time.monotonic() - start

        stdout_size = len(stdout_path.read_bytes().strip())
        output_files = [p for p in cwd.rglob("*") if p.is_file() and p.stat().st_size > 0]
        failed, messages = parse_ignored_errors(stderr_path, self.rules)
        strace_destinations = sorted(parse_strace(strace_path))
        netmon_events = parse_netmon(netmon_path)
        network = bool(strace_destinations or [e for e in netmon_events if e["event"] not in ("subprocess.Popen", "os.system")])

        if rc is None:
            status = "timeout"
        elif rc != 0:
            status = "error"
        elif stdout_size == 0 and not output_files:
            status = "empty"
        else:
            status = "ok"

        total = len(self.rules)
        converted = total - len(failed)
        result = {
            **combo,
            "status": status,
            "exit_code": rc,
            "duration": round(duration, 1),
            "stdout_bytes": stdout_size,
            "output_files": [str(p.relative_to(cwd)) for p in output_files][:20],
            "rules_total": total,
            "rules_failed": len(failed),
            "converted_percent": round(100 * converted / total, 1) if total and status == "ok" else None,
            "top_errors": sorted(messages.items(), key=lambda kv: -kv[1])[:10],
            "network": network,
            "network_destinations": strace_destinations[:20],
            "network_events": netmon_events[:20],
            "stderr_tail": tail(stderr_path, 15) if status != "ok" else "",
        }
        log(
            f"  -> {status}, rc={rc}, {duration:.1f}s, stdout={stdout_size} bytes, files={len(output_files)}, "
            f"failed rules={len(failed)}/{total}, network={'YES' if network else 'no'}"
        )
        # Keep result logs small: drop large stdout once evaluated.
        if not self.args.keep_output:
            stdout_path.write_text(
                f"[{stdout_size} bytes of output removed, run with --keep-output to keep it]\n", encoding="utf-8"
            )
            truncate(stderr_path)
            truncate(strace_path)
        shutil.rmtree(cwd, ignore_errors=True)
        return result

    def run(self) -> bool:
        start = time.monotonic()
        self.strace = shutil.which("strace") if not self.args.no_strace else None
        if self.strace is None:
            log("strace not available: network detection limited to Python audit hook")
        self.result["strace"] = self.strace is not None
        self.rules = count_rules(self.inputs)
        log(f"{len(self.rules)} rule files in {', '.join(self.args.rules)}")

        ok = self.setup()
        self.result["install"]["duration"] = round(time.monotonic() - start, 1)
        if ok:
            self.install_netmon()
            combos = self.combinations()
            if not combos:
                self.result["install"]["status"] = "nothing-to-test"
                ok = False
            else:
                warm_up(self.rules)
                self.result["baseline"] = self.baseline()
            for combo in combos:
                result = self.convert(combo)
                self.result["combinations"].append(result)
                ok = ok and result["status"] == "ok" and not result["network"]
        else:
            log(f"Setup failed: {self.result['install']['status']}\n{self.result['install'].get('log', '')}")
        self.result["success"] = ok
        self.result["duration"] = round(time.monotonic() - start, 1)
        self.save()
        if not self.args.keep_venv:
            shutil.rmtree(self.work, ignore_errors=True)
        return ok


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("plugin", help="Plugin identifier or UUID")
    parser.add_argument("rules", nargs="+", help="Sigma rule files or directories")
    parser.add_argument("--directory", default=str(HERE.parent / "pySigma-plugins-v1.json"), help="Plugin directory file")
    parser.add_argument("--sigma-cli", default="sigma-cli", help="pip requirement specifier for Sigma CLI")
    parser.add_argument(
        "--backend-options",
        default=str(HERE / "backend_options.json"),
        help="JSON file with backend options per plugin, target and pipeline",
    )
    parser.add_argument("--work-dir", default="work", help="Directory for virtual environments")
    parser.add_argument("--results-dir", default="results", help="Directory for results and logs")
    parser.add_argument("--timeout", type=int, default=1800, help="Timeout per conversion in seconds")
    parser.add_argument("--no-strace", action="store_true", help="Don't use strace for network monitoring")
    parser.add_argument("--keep-output", action="store_true", help="Keep conversion output")
    parser.add_argument("--keep-venv", action="store_true", help="Keep virtual environment after test")
    parser.add_argument("--no-fail", action="store_true", help="Always exit with code 0")
    args = parser.parse_args()
    pathlib.Path(args.results_dir).mkdir(parents=True, exist_ok=True)

    ok = PluginTest(args).run()
    sys.exit(0 if ok or args.no_fail else 1)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Generates a Markdown report from the JSON results of run_plugin_test.py."""

import argparse
import datetime
import html
import json
import pathlib

STATUS_ICONS = {
    "ok": "✅ ok",
    "empty": "⚠️ empty output",
    "error": "❌ error",
    "timeout": "⏱️ timeout",
}
INSTALL_STATUS = {
    "sigma-cli-failed": "❌ Sigma CLI installation failed",
    "incompatible": "⛔ not compatible with installed pySigma",
    "install-failed": "❌ plugin installation failed",
    "import-failed": "❌ Sigma CLI broken after plugin installation",
    "nothing-to-test": "⚠️ no backends or pipelines found",
    "missing": "❓ no result (job failed or cancelled)",
}


def cell(text) -> str:
    return html.escape(str(text)).replace("|", "\\|").replace("\n", " ")


def network_cell(combo) -> str:
    if not combo["network"]:
        return "no"
    targets = [e["target"] for e in combo["network_events"] if e["event"] not in ("subprocess.Popen", "os.system")]
    targets = targets or combo["network_destinations"]
    return "🌐 **yes**: " + ", ".join(f"`{cell(t)}`" for t in targets[:3])


def details(text: str) -> str:
    text = text.strip()
    if not text:
        return ""
    return f"\n<details><summary>Log</summary>\n\n```\n{text}\n```\n</details>\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results_dir", help="Directory containing <plugin>.json result files")
    parser.add_argument("--output", "-o", default="report.md")
    parser.add_argument("--json-output", help="Write aggregated results as JSON")
    parser.add_argument("--directory", help="Plugin directory to detect plugins without results")
    parser.add_argument("--plugins", help="Comma-separated list of plugin ids that were tested")
    parser.add_argument("--rules-revision", default="", help="SigmaHQ rule repository revision")
    parser.add_argument("--run-url", default="", help="URL of CI run")
    args = parser.parse_args()

    results = {}
    for path in sorted(pathlib.Path(args.results_dir).rglob("*.json")):
        if path.name == "discovery.json":
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(data, dict) and "combinations" in data:
            results[data["id"]] = data

    # Plugins that were scheduled but have no result
    if args.directory:
        directory = json.loads(pathlib.Path(args.directory).read_text(encoding="utf-8"))["plugins"]
        tested = set(args.plugins.split(",")) if args.plugins else {p["id"] for p in directory.values()}
        for uuid, plugin in directory.items():
            if plugin["id"] in tested and plugin["id"] not in results:
                results[plugin["id"]] = {
                    "id": plugin["id"], "uuid": uuid, "type": plugin["type"], "state": plugin["state"],
                    "package": plugin["package"], "install": {"status": "missing"}, "combinations": [], "success": False,
                }

    combos = [c for r in results.values() for c in r["combinations"]]
    ok_combos = [c for c in combos if c["status"] == "ok"]
    network_combos = [c for c in combos if c["network"]]
    ok_plugins = [r for r in results.values() if r.get("success")]
    inputs = next((r.get("inputs") for r in results.values() if r.get("inputs")), [])
    rules_total = next((c["rules_total"] for c in combos), None)
    sigma_cli = next((r["install"].get("sigma-cli") for r in results.values() if r["install"].get("sigma-cli")), "?")
    pysigma = next((r["install"].get("pysigma") for r in results.values() if r["install"].get("pysigma")), "?")

    out = []
    out.append("# pySigma Plugin Conversion Test Report\n")
    out.append(f"* Generated: {datetime.datetime.now(datetime.timezone.utc):%Y-%m-%d %H:%M} UTC")
    if args.run_url:
        out.append(f"* CI run: {args.run_url}")
    out.append(f"* Sigma CLI {sigma_cli}, pySigma {pysigma} (fresh installation per plugin)")
    rules_info = f"* Rules: {rules_total} rule files from SigmaHQ `{'`, `'.join(pathlib.Path(i).name for i in inputs)}`"
    if args.rules_revision:
        rules_info += f" at revision [`{args.rules_revision[:12]}`](https://github.com/SigmaHQ/sigma/tree/{args.rules_revision})"
    out.append(rules_info)
    out.append("* Conversion command: `sigma convert -t <target> [-p <pipeline>] --skip-unsupported <rules>`")
    out.append("")
    out.append("## Summary\n")
    out.append("| Metric | Value |\n|---|---|")
    out.append(f"| Plugins tested | {len(results)} |")
    out.append(f"| Plugins passed completely | {len(ok_plugins)} |")
    out.append(f"| Plugins not installable | {sum(1 for r in results.values() if r['install'].get('status') != 'ok')} |")
    out.append(f"| Backend/pipeline combinations | {len(combos)} |")
    out.append(f"| Combinations working | {len(ok_combos)} |")
    out.append(f"| Combinations with network communication | {len(network_combos)} |")
    out.append("")

    out.append("## Results\n")
    out.append(
        "Converted rules are the percentage of all rule files that were not reported as failed by Sigma CLI. "
        "Pipeline-only plugins are tested with pySigma's built-in test backend (`text_query_test`).\n"
    )
    out.append("| Plugin | State | Version | Target | Pipeline | Result | Converted rules | Network | Duration |")
    out.append("|---|---|---|---|---|---|---|---|---|")
    for plugin_id in sorted(results, key=str.lower):
        r = results[plugin_id]
        install = r["install"]
        version = install.get("plugin-version") or ""
        if install.get("status") != "ok" or not r["combinations"]:
            status = INSTALL_STATUS.get(install.get("status"), install.get("status"))
            out.append(f"| **{cell(plugin_id)}** | {r['state']} | {cell(version)} | – | – | {status} | – | – | – |")
            continue
        for c in r["combinations"]:
            pipeline = c["pipeline"] or ("*(without pipeline)*" if c.get("without_pipeline") else "*(none)*")
            percent = f"{c['converted_percent']:.1f} %" if c["converted_percent"] is not None else "–"
            out.append(
                f"| **{cell(plugin_id)}** | {r['state']} | {cell(version)} | `{cell(c['target'])}` | {cell(pipeline) if not c['pipeline'] else '`' + cell(pipeline) + '`'} "
                f"| {STATUS_ICONS.get(c['status'], c['status'])} | {percent} | {network_cell(c)} | {c['duration']:.0f} s |"
            )
    out.append("")

    problems = [r for r in results.values() if not r.get("success")]
    if problems:
        out.append("## Details of failures\n")
        for r in sorted(problems, key=lambda r: r["id"].lower()):
            out.append(f"### {r['id']}\n")
            out.append(f"Package `{r['package']}`, state `{r['state']}`\n")
            install = r["install"]
            if install.get("status") != "ok":
                out.append(f"**{INSTALL_STATUS.get(install.get('status'), install.get('status'))}**\n")
                out.append(details(install.get("log", "")))
                continue
            for c in r["combinations"]:
                if c["status"] == "ok" and not c["network"]:
                    continue
                name = c["target"] + (f" + {c['pipeline']}" if c["pipeline"] else "")
                out.append(f"* `{name}`: {STATUS_ICONS.get(c['status'], c['status'])}"
                           + (f", exit code {c['exit_code']}" if c["exit_code"] else ""))
                if c["network"]:
                    for e in c["network_events"]:
                        modules = ", ".join(e["modules"][:3]) or "unknown"
                        out.append(f"  * network: `{e['event']}` → `{e['target']}` (from {modules})")
                    if c["network_destinations"]:
                        out.append(f"  * syscall level destinations: {', '.join(c['network_destinations'][:10])}")
                if c["stderr_tail"]:
                    out.append(details(c["stderr_tail"]))
            out.append("")

    report = "\n".join(out) + "\n"
    pathlib.Path(args.output).write_text(report, encoding="utf-8")
    if args.json_output:
        pathlib.Path(args.json_output).write_text(json.dumps(list(results.values()), indent=2), encoding="utf-8")
    print(f"Report written to {args.output}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Selects the plugins to be tested by the conversion test workflow.

* With --plugins, the given plugin identifiers are selected.
* With --base-directory (pull requests), only plugins that were added or whose entry was changed
  compared to the base plugin directory are selected, except orphaned plugins. If no plugin was
  changed, but the test itself (--test-changed), the plugins given with --smoke-test are selected
  to check the test.
* Otherwise, all plugins are selected.

Plugins in state broken are never selected automatically. The result is printed as GitHub Actions
step outputs: plugins (JSON list) and plugin-list (comma-separated).
"""

import argparse
import json
import sys


def load(path: str) -> dict:
    with open(path, "rt", encoding="utf-8") as f:
        return json.load(f)["plugins"]


# Plugin states that are not tested in pull requests, e.g. when a plugin is marked as orphaned.
PULL_REQUEST_SKIPPED_STATES = {"broken", "orphaned"}


def changed_plugins(directory: dict, base: dict) -> list:
    return sorted(
        plugin["id"]
        for uuid, plugin in directory.items()
        if base.get(uuid) != plugin and plugin["state"] not in PULL_REQUEST_SKIPPED_STATES
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("directory", help="Plugin directory file")
    parser.add_argument("--plugins", default="", help="Comma-separated plugin identifiers")
    parser.add_argument("--base-directory", help="Plugin directory file of the pull request base")
    parser.add_argument("--test-changed", action="store_true", help="The conversion test itself was changed")
    parser.add_argument("--smoke-test", default="", help="Comma-separated plugins tested if only the test was changed")
    args = parser.parse_args()

    directory = load(args.directory)
    selected = [p.strip() for p in args.plugins.split(",") if p.strip()]
    if selected:
        unknown = set(selected) - {p["id"] for p in directory.values()}
        if unknown:
            sys.exit(f"Unknown plugins: {', '.join(sorted(unknown))}")
        plugins = selected
    elif args.base_directory:
        try:
            base = load(args.base_directory)
        except FileNotFoundError:
            base = {}
        plugins = changed_plugins(directory, base)
        if not plugins and args.test_changed:
            plugins = [p.strip() for p in args.smoke_test.split(",") if p.strip()]
    else:
        plugins = sorted(p["id"] for p in directory.values() if p["state"] != "broken")

    print(f"plugins={json.dumps(plugins)}")
    print(f"plugin-list={','.join(plugins)}")
    print(f"Selected plugins: {', '.join(plugins) or 'none'}", file=sys.stderr)


if __name__ == "__main__":
    main()

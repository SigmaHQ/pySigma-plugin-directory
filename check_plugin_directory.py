import json
from sigma.plugins import SigmaPluginDirectory

print("• Loading file")
with open("pySigma-plugins-v1.json", "rt") as f:
    directory = f.read()

print("• Parsing JSON")
parsed = json.loads(directory)

print("• Parsing with pySigma")
plugins = SigmaPluginDirectory.from_dict(parsed)

print("• Checking package specifiers")
from packaging.requirements import Requirement, InvalidRequirement

errors = []
for plugin in plugins.plugins.values():
    package = plugin.package
    if package.startswith("git+"):  # plain URL, e.g. git+https://github.com/...
        continue
    try:
        requirement = Requirement(package)
    except InvalidRequirement as e:
        errors.append(f"{plugin.id}: invalid package specifier '{package}': {e}")
        continue
    if requirement.specifier or requirement.marker:
        errors.append(
            f"{plugin.id}: package specifier '{package}' must not contain version specifiers or "
            "markers, the compatible version is determined by pySigma"
        )

if errors:
    print("\n".join(errors))
    raise SystemExit(1)

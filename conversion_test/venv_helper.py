"""Helper that runs *inside* the freshly created Sigma CLI virtual environment.

Sub-commands:

* ``install <directory.json> <uuid>``: installs a plugin with the regular ``sigma plugin install``
  command of Sigma CLI, but with the plugin directory loaded from a local file instead of the
  published directory on GitHub. This tests the directory as it is in the checked out revision.
* ``discover <output.json>``: writes all installed backends (targets) and processing pipelines
  together with the metadata required to build backend/pipeline combinations. For each backend
  the pipelines it already applies by itself as ``backend_processing_pipeline`` are listed, so
  they aren't passed a second time with ``-p``.
* ``install-test-backend``: registers pySigma's built-in text query test backend as conversion
  target ``plugin_conversion_test``. It is used to exercise pipeline-only plugins.
"""

import importlib.metadata
import json
import pathlib
import sys

TEST_BACKEND_ID = "plugin_conversion_test"


def install(directory_path: str, plugin_uuid: str) -> None:
    from sigma.plugins import SigmaPluginDirectory

    with open(directory_path, "rt", encoding="utf-8") as f:
        directory_data = json.load(f)

    def local_directory(cls, *args, **kwargs):
        return cls.from_dict(directory_data)

    SigmaPluginDirectory.default_plugin_directory = classmethod(local_directory)

    from sigma.cli.main import main

    sys.argv = ["sigma", "plugin", "install", "--uuid", plugin_uuid]
    main()


def backend_pipelines(backend, pipelines: dict) -> list:
    """Return identifiers of the installed pipelines that are equal to the backend processing
    pipeline of the backend. The backend applies this pipeline anyway, passing it again with
    ``-p`` would apply it twice."""
    backend_pipeline = getattr(backend, "backend_processing_pipeline", None)
    if backend_pipeline is None or not getattr(backend_pipeline, "items", None):
        return []
    matches = []
    for identifier, pipeline in pipelines.items():
        try:
            if pipeline == backend_pipeline:
                matches.append(identifier)
        except Exception:
            continue
    return sorted(matches)


def discover(output_path: str) -> None:
    from sigma.plugins import InstalledSigmaPlugins

    plugins = InstalledSigmaPlugins.autodiscover(include_validators=False)
    resolver = plugins.get_pipeline_resolver()

    pipelines = {}
    pipeline_objects = {}
    for identifier, pipeline in resolver.list_pipelines():
        pipeline_objects[identifier] = pipeline
        pipelines[identifier] = {
            "name": str(pipeline.name),
            "allowed_backends": sorted(pipeline.allowed_backends),
        }

    targets = {}
    for identifier, backend in plugins.backends.items():
        targets[identifier] = {
            "name": str(getattr(backend, "name", identifier)),
            "requires_pipeline": bool(getattr(backend, "requires_pipeline", False)),
            "formats": sorted(getattr(backend, "formats", {}).keys()),
            "module": backend.__module__,
            "backend_pipelines": backend_pipelines(backend, pipeline_objects),
        }

    packages = {}
    for dist in importlib.metadata.distributions():
        name = dist.metadata["Name"]
        if name:
            packages[name.lower()] = dist.version

    with open(output_path, "wt", encoding="utf-8") as f:
        json.dump({"targets": targets, "pipelines": pipelines, "packages": packages}, f, indent=2)


def install_test_backend() -> None:
    import sigma.backends

    target_dir = pathlib.Path(list(sigma.backends.__path__)[0]) / TEST_BACKEND_ID
    target_dir.mkdir(exist_ok=True)
    (target_dir / "__init__.py").write_text(
        "from sigma.backends.test import TextQueryTestBackend\n\n"
        f"backends = {{{TEST_BACKEND_ID!r}: TextQueryTestBackend}}\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    command = sys.argv[1]
    if command == "install":
        install(sys.argv[2], sys.argv[3])
    elif command == "discover":
        discover(sys.argv[2])
    elif command == "install-test-backend":
        install_test_backend()
    else:
        sys.exit(f"Unknown command {command}")

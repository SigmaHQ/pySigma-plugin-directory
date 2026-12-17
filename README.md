# pySigma-plugin-directory
Directory of pySigma backend, processing pipeline and validator projects.

## Purpose

[pySigma](https://github.com/SigmaHQ/pySigma) is a library for handling and conversion of [Sigma
rules](https://github.com/SigmaHQ/sigma). It is extensible by design and support for particular target query languages
(so-called backends) and processing pipelines that transform Sigma rules between data models are implemented as separate
projects to keep the pySigma core as small as possible. In addition, Sigma rule validators can be also implemented as
separate projects and should be if the implemented checks have a special purpose or a backend-specific.

## Usage

The directory is contained in `pySigma-plugins-v1.json`. Generation of a human readable directory is planned. Use it for
finding the backend you need or for your own Sigma frontend. [Sigma CLI](https://github.com/SigmaHQ/sigma-cli) will use
it for installation of additional components as plugins instead of being a bloated monolithic project that brings all
backends with it while you only need few of them.

## Versioning

The `v1` in the file name refers to the format version like APIs do. Versions from 1 will be always backwards compatible and
contain only additions. Breaking changes will increase the version number.

## Format

The JSON file containing the plugin directory contains a map at its top level that contains two elements:

* *plugins* is a map from UUIDs to plugin descriptions.
* an optional item *note* that can contain information intended for consumers of the directory, e.g. deprecation notes
  etc. These should be displayed to the users of such frontend applications.

```json
{
    "note": "...",
    "plugins": { ... },
}
```

Each of these sections is another map that maps an identifier to the plugin specification:

```json
"UUID": {
    "id": "plugin-identifier",
    "type": "backend",
    "description": "xxx backend converting into yyy queries ...",
    "package": "pySigma-backend-...",
    "project-url": "https://github.com/SigmaHQ/pySigma-backend-...",
    "report-issue-url": "https://github.com/SigmaHQ/pySigma-backend-.../issues/new",
    "state": "stable",
    "pysigma-version": "^0.8.1"
}
```

* *UUID* is a [RFC 4122](https://www.rfc-editor.org/rfc/rfc4122)-compliant unique identifier that is used as primary key
  for identification and reference of plugins. This UUID is intended to be used internally by tools to keep a link
  between local usage and the plugin directory. User interfaces should use the more user-friendly *id* identifier
  described below.
* *id* is a short identifier that can be used by other tools to refer to plugins for installation etc. It
  should be as short as possible and ideally only contain the target system name, e.g. `splunk`. In cases where multiple
  implementations of a plugin for the same backend exist, all backend identifiers are extended by a publisher or
  maintainer identifier: *target-publisher*. Because the identifier can change in the life of a plugin it shouldn't be
  used to refer to it technically. The plugin UUID is intended for this purpose.
* *type* contains the type of the plugin:
  * a *backend* plugin might contain the backend itself as well as supporting processing pipelines and validators.
  * a *pipeline* plugin only contains processing pieplines without a backend.
  * a *validator* plugin only contains rule validation classes.
* *description* is a short description of the plugin that should include the full name of the target system, most
  important output formats and other useful information. It should fit into not more than 120 characters, such that it
  should be possible to display it in one line in many working conditions.
* *package* is a pip package specifier. Most useful are PyPI package names like `pySigma-backend-splunk` and `git+https`
  URLs that contain a Git repository URL with a branch specifier. A PyPI package should be preferred because plugins
  only available via Git repositories have certain restricitons that can make the integration of a plugin into a script
  impossible. A PyPI package name can contain [extras](https://packaging.python.org/en/latest/specifications/dependency-specifiers/#extras)
  if the plugin requires optional dependencies, e.g. `pySigma-backend-example[engine]`. Version specifiers and
  environment markers are not allowed, because the plugin version compatible with the used pySigma version is determined
  by pySigma. Extras are supported by pySigma from version 2.5.0, older versions consider such
  plugins as incompatible.
* *project-url* is a URL to a project package. If the plugin source code is hosted on GitHub it is a good choice for
  this attribute.
* *report-issue-url* is a URL for reporting issues for the plugin. For projects hosted on GitHub or similar platforms
  this should be the link to the issue creation page of the project. Another possibility is a [`mailto:`
  URL](https://www.rfc-editor.org/rfc/rfc2368) with an e-mail address, subject etc.
* *state* describes the state of the plugin:
  * `stable` if the plugin is in a working state.
  * `testing` if the plugin is working but might have some issues because it is not yet finished.
  * `devel` if the plugin is under development and important functionality is missing.
  * `broken` if the plugin is in a dysfunctional state but still maintained. Broken plugins are not covered by tests and
    shouldn't be displayed to users in user interfaces.
  * `orphaned` is a state that described that the plugin is not maintained anymore. Such plugins shouldn't normally
    be displayed to the users.
* *capabilities* describes the capabilities implemented by the backend:
  * *event_count_correlation_conversion*: backend supports conversion of event count correlation rules.
  * *value_count_correlation_conversion*: backend supports conversion of value count correlation rules.
  * *temporal_correlation_conversion*: backend supports conversion of temporal correlation rules.
  * *ordered_temporal_correlation_conversion*: backend supports conversion of ordered temporal correlation rules.
* *pysigma-version* (deprecated) defines the required pySigma version in [PEP 440 version
  specifier](https://peps.python.org/pep-0440/#version-specifiers). This information can be used by other tools to
  verify compatibility of a plugin with their used version of pySigma.

### Deprecation of pysigma-version

From pySigma 1.0.1 and 0.11.24 the plugin compatibility check by default does not uses the static version information
from the plugin directory stored in `pysigma-version`, but instead dynamically determines from the PyPI package if and
which version is compatible with the current pySigma version. Therefore, the attribute is not required in the directory
anymore and will be removed in version 2 of the plugin directory.

## Useful Resources

* [pySigma backend and pipeline cookiecutter template](https://github.com/SigmaHQ/cookiecutter-pySigma-backend/) for
  starting new projects.
* Micah Babinski's great [blog post about developing a backend](https://micahbabinski.medium.com/creating-a-sigma-backend-for-fun-and-no-profit-ed16d20da142).
## Plugin Conversion Test

The workflow [Plugin Conversion Test](.github/workflows/conversion-test.yml) runs weekly on Friday evening, in pull requests
(see below) and manually via *workflow dispatch*. It tests each plugin from the directory (except plugins in state
`broken`):

1. A fresh virtual environment with the current Sigma CLI is created for each plugin, so plugins can't influence each
   other by their dependencies.
2. The plugin is installed with `sigma plugin install`, but with the plugin directory from this repository instead of the
   published one.
3. The rules of the [SigmaHQ rule repository](https://github.com/SigmaHQ/sigma) are converted with each combination of
   backend and processing pipeline provided by the plugin with `sigma convert --skip-unsupported`. Pipelines that a
   backend already applies by itself as backend processing pipeline are not passed again with `-p` for this backend,
   because they would be applied twice. Pipeline-only plugins are tested with pySigma's built-in test backend.
4. A conversion is successful if Sigma CLI doesn't fail and produces output on standard output or as file. Further, it
   is checked if any network communication takes place during conversion with strace and a Python audit hook.

Some plugins require backend options to convert at all, e.g. the AWS region for the table names of the Athena Security
Lake pipeline. These options are configured per plugin, target and pipeline in
[`conversion_test/backend_options.json`](conversion_test/backend_options.json) and passed with `-O key=value` to the
matching conversions. In pull requests, plugins whose backend options are changed are tested, too.

Each plugin is rated with a grade from A to F based on the converted rules (coverage), failed backend/pipeline
combinations and the conversion performance relative to a baseline conversion with pySigma's test backend. Network
communication limits the grade to D. The rating is described in [`conversion_test/rating.py`](conversion_test/rating.py).
The report further contains the runtime of each plugin test.

In pull requests, only plugins that are added or whose entry was changed are tested, except plugins in state
`orphaned`. If a pull request only changes the
test itself, it is checked with a single plugin.

In pull requests, the test job of a plugin fails if the plugin can't be installed, a conversion fails or produces no
output, or network communication is detected. In scheduled and manual runs, failing plugins are only reflected in the
report. The report is shown in the summary of the workflow run and is available as artifact. The test can also be run locally:

```bash
git clone https://github.com/SigmaHQ/sigma.git
python conversion_test/run_plugin_test.py splunk sigma/rules
python conversion_test/generate_report.py results
```

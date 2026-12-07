# Releasing

A version tag on `main` starts the [release workflow](.github/workflows/release.yml). It checks the version, runs the
Docker tests, builds the source distribution and wheel, publishes them to PyPI, and attaches them and the changelog
notes to the GitHub release.

1. Set `__version__` in `src/pdigger_outdoors_sdk/_version.py`. The package metadata and user agent read that value.
2. Date the version's heading in `CHANGELOG.md` and merge to `main`.
3. Wait for CI to pass on that commit, then tag it and push the tag. For version 0.1.0, use `git tag v0.1.0` and
   `git push origin v0.1.0`.

## What the repository needs

- Configure PyPI trusted publishing for project `pdigger-outdoors-sdk`, owner `eprojac`, repository
  `pdigger-outdoors-sdk-python`, workflow `release.yml` and environment `pypi`. Before the first release, use a
  pending publisher.
- Create the `pypi` GitHub environment. Required reviewers can review each publish.
- Protect `main` with the CI checks required for release. GitHub supplies the token for the release, and PyPI uses
  trusted publishing.

## Publish on GitHub only

Before pushing the tag, set the repository Actions variable `SDK_GITHUB_ONLY_TAG` to the full tag name, including
the leading `v`. The workflow tests the tag, builds the wheel and source archive and saves them in the `dist`
artifact. Download that artifact and attach both files when you publish the GitHub release. Version 0.1.0 was
released this way: it is not on PyPI.

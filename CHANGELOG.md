# Changelog

All notable changes to `struct_agent` are recorded in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[semantic versioning](https://semver.org/). The code of the paper is the git tag `v2.1-paper`.

## [Unreleased]

### Added
- `inspect_project` and `validate_model` report shell elements (counts, and the shape and normal warnings of CSI
  Analysis Reference Manual §10.2.1) when a model has them. The keys appear only then, so frame-model outputs are
  unchanged. No agent tool analyzes shells yet; an analysis of a model with shells fails with fem3d's message.

# Release Notes

## v0.2.0 - 2026-06-04

This release builds on v0.1.0 with agent automation, fuller documentation, and CLI polish.

### Added

- Added a ContextSlice MCP server in `mcp/server.py`.
  - Exposes `ctxslice_run`, `ctxslice_index`, and `ctxslice_stats`.
  - Lets MCP-compatible agents run ContextSlice automatically before coding tasks.
  - Returns generated `.ctxslice.md` content directly as tool output.
- Added MCP setup documentation in `mcp/README.md`.
  - Covers Claude Desktop configuration.
  - Explains how agents should use `HIGH RELEVANCE`, `MEDIUM RELEVANCE`, and `DEPENDENCY SURFACE` sections.
- Added Cursor agent rules in `.cursorrules`.
  - Instructs Cursor Agent to run `ctxslice` before coding tasks.
  - Keeps the agent scoped to generated context unless it hits a concrete blocker.
- Added long-form user documentation in `docs/ContextSlice-UserDocumentation.md`.
  - Includes installation, first run, CLI reference, Cursor usage, Claude usage, GitHub Copilot workflows, tips, and troubleshooting.
- Added README sections describing ContextSlice as a sparse context compiler for coding agents.

### Fixed

- Fixed root CLI version handling so `ctxslice --version` can run without requiring a subcommand.
- Fixed installed version lookup to read the `ContextSlice` distribution metadata instead of falling back to `dev`.
- Fixed README support copy to reference ContextSlice.

### Changed

- Bumped package version from `0.1.0` to `0.2.0`.
- Bumped MCP server reported version from `0.1.0` to `0.2.0`.

### Notes

- This release keeps the core semantic chunking, indexing, scoring, and rendering pipeline from v0.1.0.
- The main user-facing change is that ContextSlice can now be wired into agent workflows instead of being run manually every time.

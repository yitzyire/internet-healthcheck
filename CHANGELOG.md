# Changelog

## 0.4.0 - 2026-12-24

First public release.

### Added

- `config.env` for router, ISP DNS and hostname settings
- Speed tests that overlap a report are listed in it
- `GET /api/live`, the latest result of each check, so the status updates every five seconds

### Changed

- Renamed from `internet-monitor` to `internet-healthcheck`, including the service, user, folders and main file. Existing installs must [migrate](docs/migrate-from-internet-monitor.md)
- New dark dashboard with a full-screen live scene that streams speed-test data as it is measured, and separate ping, DNS and web charts
- Charts show exact values on hover, touch or with the arrow keys
- A report's headline describes the worst incident in the time window, not only the nearest cycle
- Incident labels depend on which checks failed, not just how many
- The latest status is read without scanning the full history
- The 24-hour graph shows shorter gaps in the data

### Fixed

- The dashboard no longer reports missing data when the viewing device's clock is wrong
- An unexpected error no longer stops monitoring
- A silent speed test is stopped after three minutes
- A missing tool is no longer recorded as a connection failure
- Switching graph ranges quickly no longer shows the wrong data

### Security

- Requests for unknown hostnames are refused, which blocks DNS rebinding
- Stalled connections are closed and simultaneous connections are limited
- The dashboard cannot be embedded in other sites

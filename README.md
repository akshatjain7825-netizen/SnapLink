# SnapLink

A lightweight, local-first photo transfer utility connecting Android phones with a Windows 11 laptop.

> **Current Stage:** Milestone 1 — Communication Proof of Concept (Local HTTP health check, test-message round trip, network interface discovery, and client latency measurement).

## Documentation

- [Product Requirements](docs/requirements.md)
- [System Architecture](docs/architecture.md)
- [Security & Privacy Plan](docs/security.md)
- [Roadmap & Feasibility](docs/roadmap.md)
- [Milestone 1 Manual Connectivity Tests](tests/manual/milestone1_connectivity.md)

## Quick Start (Milestone 1 PoC)

```powershell
# Activate the isolated virtual environment
.\.venv\Scripts\Activate.ps1

# Run automated unit and integration tests
python -m pytest

# Start the Milestone 1 PoC receiver on port 5050
python -m windows.app.main_poc
```

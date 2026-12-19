# Milestone 7 — Manual Verification & Field Benchmark Guide

## Automated vs. Manual Verification Boundary

- **Automated (`pytest`):**
  - 4 concurrent paired phones over live Uvicorn HTTPS, serialized clipboard lock mutual exclusion (`max_active == 1`), duplicate retry deduplication, server stop/restart recovery, resource limits, and Qt UI burst responsiveness (`tests/integration/test_reliability_and_concurrency.py`).
  - Reproducible localhost HTTPS pipeline benchmarks across 0.6 MB – 10+ MB JPEGs (`scripts/benchmark_receiver.py`).
- **Manual (requires project owner + physical Android phone(s)):**
  - Real-world latency measurement over **Wi-Fi**, **Mobile Hotspot**, and **USB Tethering**.
  - Mid-session network switch / airplane-mode toggle + Retry verification.
  - Concurrent transfers from two physical phones (if a second phone is available).

---

## Step-by-Step Verification

1. Launch SnapLink Desktop (`python -m windows.app.main`).
2. **Latency Check (Wi-Fi / Hotspot / USB Tethering):**
   - Capture and send 3 photos on each transport and record the duration shown in the green mobile toast (`Copied to Windows clipboard (<N> ms)`).
   - Compare against the `< 1000 ms` target for typical camera JPEGs.
3. **Network Interruption & Auto-Recovery:**
   - Capture a photo, switch Wi-Fi off briefly on the phone, tap **Send to Windows** (confirm timeout/network error keeps the preview intact).
   - Re-enable Wi-Fi (confirm status returns to **Connected** automatically when returning to the app or online), then tap **Retry Send** and confirm transfer succeeds without retaking.
4. **Dynamic Adapter Detection:**
   - While SnapLink Desktop is running, plug in USB Tethering and wait ~10 seconds. Confirm the new `[usb_tethering]` interface appears in **Overview** automatically.

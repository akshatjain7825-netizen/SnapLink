# Manual Gate — Milestone 8 (Native Kotlin Companion & Direct USB AOA without TCP/IP)

## Current Host Inspection Findings
- **Java JDK:** Installed (`java.exe` / `javac.exe` at `C:\Program Files\Common Files\Oracle\Java\javapath\`).
- **Android Studio / Android SDK / Gradle / ADB:** **NOT installed** on this PC (`%LOCALAPPDATA%\Android\Sdk` missing).
- **Windows Direct USB (`pyusb` / `libusb` / WinUSB):** **NOT installed**, and no physical Android phone is currently attached over USB.
- Because Milestone 8 strictly forbids installing system tooling, modifying Windows USB drivers, or labeling USB tethering as raw USB without approval, **Direct USB (`direct_usb`) remains honestly reported as `False` (`blocked_missing_tooling`)** while the `SLU2` framed binary protocol, shared Windows `UsbSessionAdapter`, and modular Kotlin companion source (`android/`) are ready.

## Prerequisites Requiring Explicit Approval Before Physical Testing
1. Install **Android Studio** + free Android SDK (API 35) and Gradle.
2. Build `android/` (`./gradlew assembleDebug` or open `android/` in Android Studio) and install the unsigned debug APK on your Android phone with Developer USB debugging/install permission (unsigned debug APK is personal-use only — do not disable Android Play Protect permanently; approve local APK install once).
3. Install `pyusb` + `libusb` in `.venv` (`pip install pyusb libusb`) and bind **only** your attached phone's Google AOA accessory VID/PID (`0x18D1:0x2D00`–`0x2D01`) to WinUSB when in accessory mode (**never** overwrite unrelated MTP/ADB drivers).

## Physical Gate Checklist (Once Prerequisites Approved)
1. **LAN Discovery (`NsdManager`):** Launch SnapLink Companion on Wi-Fi and verify it resolves `_snaplink._tcp.` with host/port/HTTPS flag.
2. **True Non-TCP Direct USB:** Turn **OFF** Wi-Fi, Mobile Data, and USB Tethering on Android. Connect via USB data cable and tap **Connect Direct USB (No TCP/IP)**.
3. Grant Android `UsbManager` accessory permission prompt, verify paired credential handshake (`MSG_HELLO` → `MSG_HELLO_ACK`), and send text + an image cleanly to Windows clipboard.
4. Unplug & replug USB cable mid-session -> confirm clean error handling & reattach recovery.
5. Revoke device in SnapLink Windows **Devices** -> confirm `unauthorized_or_revoked` rejection over Direct USB.

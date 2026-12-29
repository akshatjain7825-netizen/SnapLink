# Third-Party Licenses & Redistribution Notices

SnapLink is licensed under the **MIT License** ([LICENSE](../LICENSE)).  
All runtime, testing, and packaging dependencies are free to use (no paid APIs or cloud subscriptions required).

## Windows Receiver Dependencies

| Dependency | License | Notes |
| :--- | :--- | :--- |
| **PySide6** (`PySide6_Essentials`, `PySide6_Addons`, `shiboken6`) | LGPLv3 / GPLv3 | Packaged via PyInstaller `--onedir` so Qt shared libraries remain dynamically linked and user-replaceable. |
| **FastAPI** / **Starlette** / **Uvicorn** | MIT / BSD-3-Clause | Permissive; retain copyright notices. |
| **Pydantic** / `pydantic-core` | MIT | Permissive. |
| **python-multipart** | Apache-2.0 | Permissive. |
| **Pillow** | HPND (MIT-CNRI) | Permissive. |
| **pywin32** | PSF | Permissive. |
| **cryptography** | Apache-2.0 / BSD-3-Clause | Permissive. |
| **qrcode** | BSD-3-Clause | Permissive. |
| **psutil** | BSD-3-Clause | Permissive. |
| **PyInstaller** *(build tool)* | GPLv2 w/ Bootloader Exception | Exception allows bundling non-GPL applications. |
| **pytest** / **httpx** *(dev/test only)* | MIT / BSD-3-Clause | Not bundled in `SnapLink.exe`. |

*Note:* Direct USB packages (`pyusb`, `libusb-package`) were removed from `requirements.txt` and `windows/packaging/SnapLink.spec` in SnapLink v2.0.

## Native Android Dependencies

| Dependency | License | Notes |
| :--- | :--- | :--- |
| **AndroidX** (Core, Activity, Compose, Lifecycle, Navigation, CameraX, ExifInterface) | Apache-2.0 | Open-source Jetpack libraries. |
| **Material 3 / Material Components** | Apache-2.0 | Open-source UI components & icons. |
| **Kotlin Coroutines** | Apache-2.0 | Asynchronous runtime. |
| **OkHttp 4** | Apache-2.0 | Persistent HTTPS pooling & streaming transfers. |
| **Coil Compose** | Apache-2.0 | Local/HTTPS image preview loading. |
| **Google ML Kit Barcode Scanning (`17.3.0`)** *(bundled)* | Google ML Kit Terms (free on-device SDK) | Bundled offline model; no cloud calls or API key required. |
| **Google ML Kit Text Recognition (`16.0.1`)** *(bundled)* | Google ML Kit Terms (free on-device SDK) | Bundled offline Latin OCR; no cloud calls or API key required. |
| **JUnit 4** / **org.json** *(test only)* | EPL-1.0 / Public Domain (JSON) | Unit tests only; not shipped in APK. |

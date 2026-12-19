# Third-Party Licenses & Redistribution Notices

SnapLink itself is licensed under the **MIT License** ([LICENSE](../LICENSE)).  
All runtime, testing, and packaging dependencies are free and open source:

| Dependency | Version (Tested) | License | Redistribution / Compliance Notes |
| :--- | :--- | :--- | :--- |
| **PySide6** (`PySide6_Essentials`, `PySide6_Addons`, `shiboken6`) | `6.12.1` | **LGPLv3** / GPLv3 | Packaged via PyInstaller `--onedir` so Qt shared libraries (`.dll`/`.pyd`) remain dynamically linked and user-replaceable as required by LGPLv3. |
| **FastAPI** | `0.168.3` | MIT | Permissive; retain copyright notice. |
| **Starlette** | `1.10.0` | BSD-3-Clause | Permissive; retain copyright notice. |
| **Pydantic** / `pydantic-core` | `2.14.4` / `2.50.5` | MIT | Permissive. |
| **Uvicorn** | `0.58.0` | BSD-3-Clause | Permissive. |
| **python-multipart** | `0.0.36` | Apache-2.0 | Permissive; retain Apache-2.0 notice. |
| **Pillow** | `12.3.0` | HPND (MIT-CNRI) | Permissive. |
| **pywin32** | `312` | PSF | Permissive. |
| **cryptography** | `47.0.0` | Apache-2.0 / BSD-3-Clause | Permissive. |
| **qrcode** | `8.3.1` | BSD-3-Clause | Permissive. |
| **psutil** | `7.2.2` | BSD-3-Clause | Permissive. |
| **PyInstaller** *(build tool)* | Installed in `.venv` | **GPLv2 w/ Bootloader Exception** | Bootloader exception explicitly allows bundling non-GPL applications without imposing GPL on SnapLink. |
| **pytest** / **httpx** *(dev/test only)* | `9.2.0` / `0.29.0` | MIT / BSD-3-Clause | Not bundled in `SnapLink.exe` runtime. |

"""Download the third-party quad remeshers into vendor/ (run once after cloning).

    python setup_vendor.py

- QRemeshify 1.1.0 (QuadWild), GPL-3.0: https://github.com/ksami/QRemeshify
- Instant Meshes, BSD-3-Clause: https://github.com/wjakob/instant-meshes
The tool works without them (simplification + Blender's QuadriFlow), but organic mode needs them.
"""
import io
import os
import sys
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
VENDOR = os.path.join(HERE, "vendor")
SOURCES = [
    ("QRemeshify", "https://github.com/ksami/QRemeshify/releases/download/1.1.0/QRemeshify-1.1.0-windows.zip",
     VENDOR, os.path.join(VENDOR, "QRemeshify", "lib", "lib_quadwild.dll")),
    ("Instant Meshes", "https://instant-meshes.s3.eu-central-1.amazonaws.com/Release/instant-meshes-windows.zip",
     os.path.join(VENDOR, "InstantMeshes"), os.path.join(VENDOR, "InstantMeshes", "Instant Meshes.exe")),
]


def main():
    os.makedirs(VENDOR, exist_ok=True)
    for name, url, dest, check in SOURCES:
        if os.path.exists(check):
            print(f"{name}: already installed")
            continue
        print(f"{name}: downloading {url}")
        data = urllib.request.urlopen(url, timeout=120).read()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if z.testzip() is not None:
                sys.exit(f"{name}: archive is corrupt")
            os.makedirs(dest, exist_ok=True)
            z.extractall(dest)
        print(f"{name}: installed ({len(data) / 1e6:.1f} MB)" if os.path.exists(check) else f"{name}: FAILED")


if __name__ == "__main__":
    main()

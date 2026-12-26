# Build with: pyinstaller packaging/read-aloud.spec
import sys

from PyInstaller.utils.hooks import collect_all

root = SPECPATH + "/.."
datas = [
    (root + "/src/read_aloud/ui/assets", "read_aloud/ui/assets"),
    (root + "/LICENSE", "licences"),
    (root + "/NOTICE", "licences"),
    (root + "/THIRD_PARTY.md", "licences"),
    (root + "/packaging/GPL-3.0.txt", "licences"),
]
binaries, hidden = [], []
for package in ("piper_tts", "pypdfium2_raw", "mammoth"):
    d, b, h = collect_all(package, exclude_datas=["**/img/*", "**/train/**"])
    datas, binaries, hidden = datas + d, binaries + b, hidden + h
hidden = [h for h in hidden if ".train" not in h]

a = Analysis(
    [root + "/src/read_aloud/__main__.py"],
    pathex=[root + "/src"],
    datas=datas,
    binaries=binaries,
    hiddenimports=hidden,
    excludes=["torch", "lightning", "tensorboard", "tkinter", "PySide6.QtWebEngineCore",
              "PySide6.QtQml", "PySide6.QtQuick", "PySide6.Qt3DCore"],
)
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="Read Aloud", console=False,
    icon=root + ("/packaging/icon.icns" if sys.platform == "darwin" else "/packaging/icon.ico"))
bundle = COLLECT(exe, a.binaries, a.datas, name="Read Aloud")
if sys.platform == "darwin":
    app = BUNDLE(
        bundle,
        name="Read Aloud.app",
        icon=root + "/packaging/icon.icns",
        bundle_identifier="io.github.still-learner-pseudo.read-aloud",
        info_plist={
            "NSHighResolutionCapable": True,
            "CFBundleDocumentTypes": [
                {
                    "CFBundleTypeName": "Document",
                    "CFBundleTypeRole": "Viewer",
                    "LSHandlerRank": "Alternate",
                    "LSItemContentTypes": ["com.adobe.pdf", "public.plain-text", "org.idpf.epub-container"],
                }
            ],
        },
    )

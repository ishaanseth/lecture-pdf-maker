"""Build the Windows app:  python build.py   ->  dist/Lecture PDF Maker/Lecture PDF Maker.exe (+ a .zip)"""
import os
import shutil
import urllib.request

import PyInstaller.__main__

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = "Lecture PDF Maker"
MODEL = os.path.join(HERE, "models", "selfie_multiclass_256x256.tflite")
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/image_segmenter/"
             "selfie_multiclass_256x256/float32/latest/selfie_multiclass_256x256.tflite")


def main():
    if not os.path.exists(MODEL):
        os.makedirs(os.path.dirname(MODEL), exist_ok=True)
        print("downloading person-segmentation model ...")
        urllib.request.urlretrieve(MODEL_URL, MODEL)
    sep = os.pathsep
    PyInstaller.__main__.run([
        os.path.join(HERE, "app.py"),
        "--name", NAME,
        "--windowed",
        "--noconfirm",
        "--clean",
        "--icon", os.path.join(HERE, "ui", "icon.ico"),
        "--add-data", f"{os.path.join(HERE, 'ui')}{sep}ui",
        "--add-data", f"{os.path.join(HERE, 'models')}{sep}models",
        "--collect-all", "mediapipe",
        "--collect-data", "imageio_ffmpeg",
        "--collect-all", "yt_dlp",
        "--exclude-module", "matplotlib",
        "--exclude-module", "tkinter",
        "--distpath", os.path.join(HERE, "dist"),
        "--workpath", os.path.join(HERE, "build"),
        "--specpath", os.path.join(HERE, "build"),
    ])
    out = os.path.join(HERE, "dist", NAME)
    zip_base = os.path.join(HERE, "dist", NAME.replace(" ", "-") + "-Windows")
    shutil.make_archive(zip_base, "zip", os.path.dirname(out), NAME)
    print("built:", out)
    print("zip:  ", zip_base + ".zip")


if __name__ == "__main__":
    main()

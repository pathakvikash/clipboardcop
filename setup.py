from setuptools import setup, find_packages

with open("README.md", "r", encoding="utf-8") as fh:
    long_description = fh.read()

setup(
    name="clipboardcop",
    version="0.1.0",
    author="ClipboardCop",
    description="A macOS clipboard monitoring daemon that captures text and images",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/yourusername/clipboardcop",
    packages=find_packages(),
    classifiers=[
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.8",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "License :: OSI Approved :: MIT License",
        "Operating System :: MacOS",
        "Development Status :: 3 - Alpha",
    ],
    python_requires=">=3.8",
    install_requires=[
        "click>=8.0",
        "pyobjc>=8.0",
        "Pillow>=9.0",
    ],
    extras_require={
        # Optional: audio capture + offline transcription for the meeting
        # feature. Kept out of the core install so existing users are
        # unaffected. Install with:  pip install -e ".[meetings]"
        # You also need a Whisper backend (pick one for your hardware) and the
        # AudioTee binary -- see requirements-meetings.txt.
        "meetings": [
            "sounddevice>=0.4",
            "numpy>=1.21",
        ],
    },
    entry_points={
        "console_scripts": [
            "clipboardcop=clipboardcop.cli:cli",
        ],
    },
    include_package_data=True,
)

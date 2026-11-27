#!/bin/bash
# Installa Swing Count e le sue dipendenze (macOS, Apple Silicon o Intel).
set -e
cd "$(dirname "$0")"

xcode-select -p >/dev/null 2>&1 || { echo "Servono i Command Line Tools: esegui  xcode-select --install  e poi rilancia questo script."; exit 1; }
command -v brew >/dev/null 2>&1 || { echo "Serve Homebrew: installalo da https://brew.sh e poi rilancia questo script."; exit 1; }

echo "→ Python 3.12, Tk e ffmpeg"
brew install python@3.12 python-tk@3.12 ffmpeg
echo "→ BlackHole (driver audio virtuale)"
brew install --cask blackhole-2ch || echo "  (BlackHole non installato: potrai comunque usare il microfono)"

PY="$(brew --prefix python@3.12)/bin/python3.12"
"$PY" -m venv .venv
source .venv/bin/activate
pip install -q --upgrade pip
echo "→ librerie (qualche minuto: torch è grande)"
pip install -q setuptools wheel numpy cython
pip install -q --no-build-isolation git+https://github.com/CPJKU/madmom.git
pip install -q torch librosa sounddevice scipy soundfile matplotlib
pip install -q --no-deps git+https://github.com/mjhydri/BeatNet.git
chmod +x "Swing Count.command"
echo
echo "✓ Fatto. Avvia con doppio clic su «Swing Count.command» (oppure ./Swing\ Count.command)"

ARG PYTHON_IMAGE=python:3.13-slim-trixie@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
FROM ${PYTHON_IMAGE}

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libasound2t64 libdbus-1-3 libegl1 libgl1 libnss3 libxkbcommon-x11-0 \
        libcups2t64 libgtk-3-0t64 libpulse0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libxtst6 \
        libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 \
        libxcb-shape0 libxcb-xinerama0 xauth xvfb zstd \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUTF8=1 QTWEBENGINE_DISABLE_SANDBOX=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*

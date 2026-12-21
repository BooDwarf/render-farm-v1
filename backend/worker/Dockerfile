# Vendor-neutral GPU/CPU worker image for Blender Cycles (works on RunPod, Vast, Fly, AWS, GCP, bare-metal)
FROM nvidia/cuda:12.4.1-runtime-ubuntu22.04

ARG BLENDER_VERSION=5.3.0
ARG BLENDER_MAJOR_MINOR=5.3
ARG BLENDER_SHA256=""

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    BLENDER_BIN=/usr/local/bin/blender \
    WORKER_PORT=9000

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    python3-pip \
    curl \
    ca-certificates \
    xz-utils \
    libx11-6 \
    libxxf86vm1 \
    libxfixes3 \
    libxi6 \
    libxrender1 \
    libgl1 \
    libglu1-mesa \
    libsm6 \
    libxkbcommon0 \
    libgomp1 \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

RUN curl -fsSL "https://download.blender.org/release/Blender${BLENDER_MAJOR_MINOR}/blender-${BLENDER_VERSION}-linux-x64.tar.xz" -o /tmp/blender.tar.xz \
    && if [ -n "${BLENDER_SHA256}" ]; then echo "${BLENDER_SHA256}  /tmp/blender.tar.xz" | sha256sum -c -; fi \
    && mkdir -p /opt/blender \
    && tar -xJf /tmp/blender.tar.xz -C /opt/blender --strip-components=1 \
    && ln -sf /opt/blender/blender /usr/local/bin/blender \
    && rm -f /tmp/blender.tar.xz \
    && /usr/local/bin/blender --version

RUN pip3 install --no-cache-dir "httpx>=0.27.2,<1.0.0" "pillow>=10.4.0,<12.0.0"

WORKDIR /app
COPY . /app/worker

EXPOSE 9000
CMD ["python3", "-m", "worker.http_server"]

# SPDX-License-Identifier: AGPL-3.0-only
FROM ghcr.io/astral-sh/uv:0.14.0@sha256:5e83ebcb04b0fe28e3107164df56ad3aac19530f4bc9cb95a60ab5ccf82a929e AS uv
FROM python:3.15.3-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

COPY --from=uv /uv /usr/local/bin/uv
ENV DEBIAN_FRONTEND=noninteractive \
    PATH="/opt/odfa11y/bin:/opt/verapdf:/usr/local/bin:/usr/bin:/bin" \
    HOME=/work \
    SAL_USE_VCLPLUGIN=svp
WORKDIR /build
COPY tools/install_libreoffice.py tools/install_verapdf.py tools/native_download.py tools/native_versions.toml tools/
RUN printf '%s\n' \
        'deb [check-valid-until=no] https://snapshot.debian.org/archive/debian/20261228T000000Z/ trixie main' \
        'deb [check-valid-until=no] https://snapshot.debian.org/archive/debian-security/20261228T000000Z/ trixie-security main' \
        > /etc/apt/sources.list \
    && rm /etc/apt/sources.list.d/debian.sources \
    && apt-get update -qq \
    && apt-get install -y --no-install-recommends \
        openjdk-21-jre-headless fonts-liberation fontconfig libcairo2 libcups2t64 libdbus-1-3 \
        libglib2.0-0t64 libgssapi-krb5-2 libx11-xcb1 libxrender1 libxinerama1 libxext6 \
    && office="$(python -m tools.install_libreoffice /build/office)" \
    && ln -s "$office/soffice" /usr/local/bin/soffice \
    && python -m tools.install_verapdf /opt/verapdf \
    && rm -rf /build/office /var/lib/apt/lists/*

COPY pyproject.toml uv.lock ./
COPY dist/*.whl /build/dist/
RUN uv export --no-dev --no-emit-project --locked --output-file /build/runtime.txt \
    && uv venv /opt/odfa11y \
    && uv pip sync --python /opt/odfa11y/bin/python --require-hashes /build/runtime.txt \
    && uv pip install --python /opt/odfa11y/bin/python --no-deps /build/dist/*.whl \
    && sha256sum /build/dist/*.whl > /opt/odfa11y/wheel.sha256 \
    && rm -rf /build/* /work/.cache \
    && mkdir -p /work \
    && chown 65532:65532 /work
WORKDIR /work
USER 65532:65532
ENTRYPOINT ["odfa11y"]

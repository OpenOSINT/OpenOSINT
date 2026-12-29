FROM python:3.11-slim

WORKDIR /app

# libicu-dev + a compiler are needed once, to build PyICU (required by the
# graph view's followthemoney dependency); the compiler is purged afterwards.
RUN apt-get update && apt-get install -y --no-install-recommends \
    git build-essential pkg-config libicu-dev \
    && rm -rf /var/lib/apt/lists/*

COPY . .

# Editable on purpose: the docs mount and static files resolve relative to the
# package root. Keys saved from the UI go to $OPENOSINT_HOME/config.env, in the volume.
RUN pip install --no-cache-dir -e ".[graph,ollama,openai]" \
    && apt-get purge -y --auto-remove build-essential pkg-config

# Optional OSINT binaries available via pip
RUN pip install --no-cache-dir holehe sherlock-project sublist3r

RUN mkdir -p /app/reports /data

# Keys, graph.db and session history live here; mount a volume on it to keep them. There is no
# VOLUME line on purpose: Railway refuses to build an image that has one.
ENV OPENOSINT_HOME=/data

# The image may end up on a public address, so it asks for a password: one generated
# at the first start and printed once in the log, or OPENOSINT_SETUP_TOKEN.
ENV OPENOSINT_REQUIRE_LOGIN=1

EXPOSE 8080

# --allow-remote is required for a non-loopback bind (GHSA-cqr4-hcfp-m6m4); the login above is
# what protects it. Hosting platforms choose the port through $PORT.
# /app/.env stays a symlink into the data volume so a /data/.env from an older
# release keeps loading (and is copied to /data/config.env once). It dangles until
# such a file exists, so the "Loaded .env" line only appears once there really is one.
CMD ["sh", "-c", "ln -sf /data/.env /app/.env && exec openosint web --host 0.0.0.0 --port ${PORT:-8080} --no-browser --allow-remote"]

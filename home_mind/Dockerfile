ARG BUILD_FROM
FROM python:3.13-alpine
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# tzdata: without it TZ is ignored and every "today" is UTC
RUN apk add --no-cache tzdata
# Obsidian Sync (0.76): Obsidian's own headless client, `ob` (needs Node 22+). better-sqlite3 comes prebuilt for
# musl; if a build has none it compiles, so the build tools are there for that and removed again.
RUN apk add --no-cache nodejs npm \
 && apk add --no-cache --virtual .ob-build python3 make g++ \
 && npm install -g --omit=dev obsidian-headless@0.0.14 \
 && ob --help >/dev/null \
 && npm cache clean --force && apk del .ob-build && rm -rf /root/.npm /tmp/*
RUN pip install --no-cache-dir "aiohttp>=3.10,<4" "metaphone==0.6" "libzim>=3.4,<5" "numpy>=1.26,<3" "cryptography>=42" "pypdf>=4"
COPY rootfs /
WORKDIR /app
CMD ["python", "-m", "homemind"]

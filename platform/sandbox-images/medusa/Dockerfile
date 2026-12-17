# Toolchain image for the target app (Medusa). It holds no repository code and
# no secrets: the workspace is mounted, so one image serves every base commit.
# OpenCode is added in M1.
FROM node:22-bookworm-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates git ripgrep python3 make g++ procps \
 && rm -rf /var/lib/apt/lists/*

ENV CI=true \
    HUSKY=0 \
    TURBO_TELEMETRY_DISABLED=1 \
    MEDUSA_DISABLE_TELEMETRY=1 \
    YARN_ENABLE_TELEMETRY=0 \
    YARN_GLOBAL_FOLDER=/work/yarn \
    HOME=/work/home

# `node` is uid 1000.
USER node
WORKDIR /work/medusa
CMD ["bash"]

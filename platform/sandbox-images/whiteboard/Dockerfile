# Toolchain image for the target app (whiteboard). It holds no repository code and no
# secrets: the workspace is mounted at /work/repo, so one image serves every commit.
# The Playwright image brings Node and Chromium with its system libraries.
FROM mcr.microsoft.com/playwright:v1.66.0-noble@sha256:34fd38488e4367bb217f88795119f8f07eb2822ee8684d7f24d3430945319bbe

RUN apt-get update \
 && apt-get install -y --no-install-recommends ripgrep \
 && rm -rf /var/lib/apt/lists/*

# The repo's test dependencies live outside the workspace, so tests run with no network.
# The runner links /work/repo/node_modules here.
COPY package.json package-lock.json /opt/sfai/deps/
RUN cd /opt/sfai/deps && npm ci --no-fund --no-audit && npm cache clean --force

# The coding agent. It talks to the LLM gateway only; see platform/sandbox-images/README.md.
ARG OPENCODE_VERSION=1.19.6
RUN npm install -g --no-fund --no-audit opencode-ai@${OPENCODE_VERSION} && npm cache clean --force

ENV HOME=/work/home \
    OPENCODE_DISABLE_AUTOUPDATE=1 \
    OPENCODE_DISABLE_MODELS_FETCH=1 \
    OPENCODE_DISABLE_LSP_DOWNLOAD=1 \
    OPENCODE_DISABLE_DEFAULT_PLUGINS=1 \
    NPM_CONFIG_UPDATE_NOTIFIER=false \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

USER pwuser
WORKDIR /work/repo
CMD ["bash"]

# check=skip=InvalidDefaultArgInFrom
# Build CSS, then the development and production app images.
# docker-bake.hcl and docker-compose.yml pass the versions from versions.env and stop if one is missing.
ARG PYTHON_VERSION
ARG NODE_VERSION
# Compile the CSS copied into both app images.
FROM node:${NODE_VERSION} AS css-builder
WORKDIR /build
COPY package*.json ./
RUN npm ci
COPY app/static/src/css ./app/static/src/css
COPY app/static/js ./app/static/js
COPY app/templates ./app/templates
RUN mkdir -p app/static/dist/css && npm run build:css

# Install Python dependencies and Chromium for PDF generation.
FROM python:${PYTHON_VERSION} AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 FLASK_DEBUG=0 \
    FLASK_APP=app:create_app FLASK_SKIP_DOTENV=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
WORKDIR /app
# --no-install-recommends: only what is listed (each Chromium library below is named on purpose).
RUN apt-get update && apt-get install -y --no-install-recommends \
    shared-mime-info \
    fonts-liberation \
    curl \
    # System dependencies for Playwright Chromium
    libnss3 \
    libnspr4 \
    libatk1.0-0 \
    libatk-bridge2.0-0 \
    libcups2 \
    libdrm2 \
    libdbus-1-3 \
    libxkbcommon0 \
    libxcomposite1 \
    libxdamage1 \
    libxfixes3 \
    libxrandr2 \
    libgbm1 \
    libpango-1.0-0 \
    libcairo2 \
    libasound2 \
    libatspi2.0-0 \
    libxshmfence1 \
    # Playwright's Node driver (since 1.66)
    libatomic1 \
    fonts-noto-color-emoji \
    # Cleanup
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

COPY requirements/ ./requirements/
RUN pip install --no-cache-dir --require-hashes -r requirements/prod.txt \
    && playwright install chromium

# Add tools for local development and automated tests.
FROM base AS dev
# Keep the browser fonts used by the approved screenshots.
RUN playwright install-deps chromium
# Python is told not to write bytecode at run time, so compile the libraries once here.
RUN python -m compileall -q /usr/local/lib
RUN pip install --no-cache-dir --require-hashes -r requirements/dev.txt
# Copy Node and npm to run JavaScript and CSS tests.
COPY --from=css-builder /usr/local/bin/node /usr/local/bin/node
COPY --from=css-builder /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm
COPY --from=css-builder /build/node_modules ./node_modules
COPY . .
COPY --from=css-builder /build/app/static/dist/css ./app/static/dist/css
ENV APP_ENV=development
EXPOSE 5000
CMD ["flask", "run", "--host=0.0.0.0"]

# Package the app for deployment and run it without root privileges.
FROM base AS prod
# Chromium in /ms-playwright stays owned by root and read-only for the application user.
# The fixed IDs let docker-compose.prod.yml hand the database and Redis passwords to this user alone (Compose secrets are owned by a numeric uid).
RUN groupadd -r -g 10001 appuser && useradd -r -u 10001 -g appuser appuser \
    && mkdir -p logs app/static/tmp \
    && chown appuser:appuser /app logs app/static/tmp
COPY --chown=appuser:appuser app/ ./app/
COPY --chown=appuser:appuser config.py gunicorn.conf.py log_redaction.py run_scheduler.py ./
COPY --chown=appuser:appuser migrations/ ./migrations/
COPY --from=css-builder --chown=appuser:appuser /build/app/static/dist/css ./app/static/dist/css
ARG BMH_VERSION=dev
ENV APP_ENV=production STATIC_FILE_VERSION=${BMH_VERSION} BMH_VERSIONED_ASSETS=true
LABEL io.bmh.app="true"
USER appuser
EXPOSE 5000
CMD ["gunicorn", "--config", "gunicorn.conf.py", "app:create_app()"]

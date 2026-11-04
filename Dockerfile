# check=skip=InvalidDefaultArgInFrom
# The image versions come from versions.env through Compose, which stops if one is missing.
# Build CSS, then build the development or production app image.
# Load the Python and Node versions from versions.env.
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
RUN apt-get update && apt-get install -y \
    build-essential \
    libffi-dev \
    shared-mime-info \
    fonts-liberation \
    wget \
    unzip \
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
RUN groupadd -r appuser && useradd -r -g appuser appuser \
    && mkdir -p logs app/static/tmp \
    && chown -R appuser:appuser /app /ms-playwright \
    && chmod -R 750 /ms-playwright
COPY --chown=appuser:appuser app/ ./app/
COPY --chown=appuser:appuser config.py gunicorn.conf.py run_scheduler.py ./
COPY --chown=appuser:appuser scripts/init_database.py ./scripts/init_database.py
COPY --chown=appuser:appuser migrations/ ./migrations/
COPY --from=css-builder --chown=appuser:appuser /build/app/static/dist/css ./app/static/dist/css
ARG BMH_VERSION=dev
ENV APP_ENV=production STATIC_FILE_VERSION=${BMH_VERSION} BMH_VERSIONED_ASSETS=true
LABEL io.bmh.app="true" org.opencontainers.image.revision="${BMH_VERSION}"
USER appuser
EXPOSE 5000
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:5000/health || exit 1
CMD ["gunicorn", "--config", "gunicorn.conf.py", "app:create_app()"]

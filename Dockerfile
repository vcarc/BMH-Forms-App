# Build stage for Tailwind CSS
FROM node:18 AS css-builder

WORKDIR /build
COPY package*.json ./
RUN npm install

COPY tailwind.config.js postcss.config.js ./
COPY app/static/src/css ./app/static/src/css
COPY app/templates ./app/templates
RUN mkdir -p ./app/static/dist/css
RUN npm run build:css

# Main Python stage
FROM python:3.9-slim

# Set the working directory inside the container
WORKDIR /app

# Install system dependencies for Playwright
RUN apt-get update && apt-get install -y \
    build-essential \
    libffi-dev \
    shared-mime-info \
    fonts-liberation \
    # Additional dependencies for healthcheck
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
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

# Set Playwright browsers path BEFORE installation
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

# Copy the requirements.txt file into the container
COPY requirements.txt .

# Install Python dependencies and Playwright browsers
RUN pip install --no-cache-dir -r requirements.txt && \
    playwright install chromium && \
    playwright install-deps chromium || true

# Create directory for temporary files
RUN mkdir -p /app/app/static/tmp && chmod 777 /app/app/static/tmp

# Copy the built CSS from the css-builder stage
COPY --from=css-builder /build/app/static/dist/css ./app/static/dist/css

# Copy the rest of the application code into the container
COPY . .

# Expose port 5000 to allow access to the Flask app
EXPOSE 5001

# Set environment variables for Flask
ENV FLASK_APP=app
ENV FLASK_ENV=development

# Run the Flask app
CMD ["flask", "run", "--host=0.0.0.0"]

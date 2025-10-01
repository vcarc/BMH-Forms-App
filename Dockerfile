# Build stage for Tailwind CSS
FROM node:18 AS css-builder

WORKDIR /build
COPY package*.json ./
RUN npm install

COPY tailwind.config.js postcss.config.js ./
COPY app/static/src/css ./app/static/src/css
RUN mkdir -p ./app/static/dist/css
RUN npm run build:css

# Main Python stage
FROM python:3.9-slim

# Set the working directory inside the container
WORKDIR /app

# Install system dependencies for Chromium (Puppeteer), plotly/kaleido
RUN apt-get update && apt-get install -y \
    build-essential \
    libcairo2 \
    libpango-1.0-0 \
    libpangocairo-1.0-0 \
    libgdk-pixbuf-xlib-2.0-0 \
    libffi-dev \
    shared-mime-info \
    fonts-liberation \
    # Additional dependencies for plotly/kaleido and healthcheck
    wget \
    unzip \
    curl \
    # Chromium and dependencies for Puppeteer
    chromium \
    chromium-driver \
    fonts-noto-color-emoji \
    libxss1 \
    libappindicator3-1 \
    libnss3 \
    libgbm1 \
    libasound2 \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

# Copy the requirements.txt file into the container
COPY requirements.txt .

# Install dependencies from the requirements.txt file
RUN pip install --no-cache-dir -r requirements.txt

# Ensure plotly and kaleido are properly installed
RUN pip install --no-cache-dir plotly==5.14.1 kaleido==0.2.1

# Create directory for temporary chart images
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

# Set Puppeteer to use system Chromium
ENV PUPPETEER_SKIP_CHROMIUM_DOWNLOAD=true
ENV PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium

# Run the Flask app
CMD ["flask", "run", "--host=0.0.0.0"]

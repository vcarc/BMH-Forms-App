# Nginx Dockerfile for BMH Forms App (production)
# Builds Tailwind CSS and bakes static assets into the image.

FROM node:24-alpine AS css-builder

WORKDIR /build

COPY package*.json ./
RUN npm ci

COPY app/static/src/css ./app/static/src/css
COPY app/static/js ./app/static/js
COPY app/templates ./app/templates

RUN mkdir -p ./app/static/dist/css
RUN npm run build:css

FROM nginx:alpine

# Install certbot, openssl, and gettext (for envsubst)
RUN apk add --no-cache certbot openssl gettext

# Bake production config as the active nginx.conf (start script must not swap confs)
COPY nginx/prod/nginx.conf /etc/nginx/nginx.conf
COPY nginx/prod/default-routing.conf /etc/nginx/default-routing.conf

# Create directories for SSL certificates and certbot
RUN mkdir -p /etc/nginx/ssl /var/www/certbot

# Create startup script
COPY nginx/start-nginx.sh /start-nginx.sh
RUN chmod +x /start-nginx.sh

# Bake static files into the image (nginx serves /static from /app/static)
COPY app/static/ /app/static/
COPY --from=css-builder /build/app/static/dist/css/ /app/static/dist/css/

# Expose ports
EXPOSE 80 443

# Use custom startup script
CMD ["/start-nginx.sh"]

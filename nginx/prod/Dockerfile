# Nginx Dockerfile for BMH Forms App (production)
# Pure proxy: static files come from the application image.

FROM nginx:1.30-alpine

# Install certbot, openssl, and gettext (for envsubst)
RUN apk add --no-cache certbot openssl gettext

# Bake production config as the active nginx.conf (start script must not swap confs)
COPY nginx/prod/nginx.conf /etc/nginx/nginx.conf
COPY nginx/prod/default-upstream.conf /etc/nginx/default-upstream.conf

# Create directories for SSL certificates and certbot
RUN mkdir -p /etc/nginx/ssl /var/www/certbot

# Create startup script
COPY nginx/start-nginx.sh /start-nginx.sh
RUN chmod +x /start-nginx.sh

# Expose ports
EXPOSE 80 443

# Use custom startup script
CMD ["/start-nginx.sh"]

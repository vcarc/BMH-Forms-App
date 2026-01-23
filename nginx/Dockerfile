# Nginx Dockerfile for BMH Forms App
FROM nginx:alpine

# Install certbot, openssl, and gettext (for envsubst)
RUN apk add --no-cache certbot openssl gettext

# Copy nginx configuration (production by default)
COPY nginx.conf /etc/nginx/nginx.conf

# Create directories for SSL certificates and certbot
RUN mkdir -p /etc/nginx/ssl /var/www/certbot

# Create startup script
COPY start-nginx.sh /start-nginx.sh
RUN chmod +x /start-nginx.sh

# Expose ports
EXPOSE 80 443

# Use custom startup script
CMD ["/start-nginx.sh"]

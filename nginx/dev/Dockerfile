# Nginx Dockerfile for BMH Forms App - Development
FROM nginx:1.30-alpine

# Install certbot and openssl for SSL certificate management
RUN apk add --no-cache certbot openssl

# Bake development config as the active nginx.conf (start script must not swap confs)
COPY dev/nginx.conf /etc/nginx/nginx.conf

# Create directories for SSL certificates and certbot
RUN mkdir -p /etc/nginx/ssl /var/www/certbot

# Create startup script
COPY start-nginx.sh /start-nginx.sh
RUN chmod +x /start-nginx.sh

# Expose ports
EXPOSE 80 443

# Use startup script as entrypoint
ENTRYPOINT ["/start-nginx.sh"]
CMD ["nginx", "-g", "daemon off;"]

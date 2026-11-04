# check=skip=InvalidDefaultArgInFrom
# The image versions come from versions.env through Compose, which stops if one is missing.
# Build the local web server for development HTTPS.
ARG NGINX_VERSION
FROM nginx:${NGINX_VERSION}

# Install certbot and openssl for SSL certificate management
RUN apk add --no-cache certbot openssl

# Copy the local server configuration.
COPY dev/nginx.conf /etc/nginx/nginx.conf

# Create directories for SSL certificates and certbot
RUN mkdir -p /etc/nginx/ssl /var/www/certbot

# Copy the script that prepares HTTPS and starts Nginx.
COPY start-nginx.sh /start-nginx.sh
RUN chmod +x /start-nginx.sh

# Expose ports
EXPOSE 80 443

# Use startup script as entrypoint
ENTRYPOINT ["/start-nginx.sh"]
CMD ["nginx", "-g", "daemon off;"]

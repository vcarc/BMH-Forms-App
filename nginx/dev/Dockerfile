# check=skip=InvalidDefaultArgInFrom
# The image versions come from versions.env through Compose, which stops if one is missing.
# Build the local web server for development HTTPS.
ARG NGINX_VERSION
FROM nginx:${NGINX_VERSION}

# Install openssl for the development certificate
RUN apk add --no-cache openssl

# Copy the local server configuration.
COPY dev/nginx.conf /etc/nginx/nginx.conf

# Copy the script that prepares HTTPS and starts Nginx.
COPY --chmod=755 start-nginx.sh /start-nginx.sh

# Expose ports
EXPOSE 80 443

CMD ["/start-nginx.sh"]

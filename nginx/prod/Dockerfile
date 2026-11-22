# check=skip=InvalidDefaultArgInFrom
# The image versions come from versions.env through docker-bake.hcl, which stops if one is missing.
# Build the web server for staging and production HTTPS.
# Deployment supplies the static files from the application image.
ARG NGINX_VERSION
FROM nginx:${NGINX_VERSION}

# Install openssl and gettext (for envsubst). Renewal runs in the certbot container.
RUN apk add --no-cache openssl gettext

# Copy the server configuration used after deployment.
COPY nginx/prod/nginx.conf /etc/nginx/nginx.conf
COPY nginx/prod/default-upstream.conf /etc/nginx/default-upstream.conf
# Copy the page Nginx serves itself while the application is unreachable.
COPY nginx/prod/maintenance.html /usr/share/nginx/maintenance/maintenance.html

# Copy the script that prepares HTTPS and starts Nginx.
COPY --chmod=755 nginx/start-nginx.sh /start-nginx.sh

# Expose ports
EXPOSE 80 443

# Use custom startup script
CMD ["/start-nginx.sh"]

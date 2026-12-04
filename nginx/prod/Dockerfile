# check=skip=InvalidDefaultArgInFrom
# The image versions come from versions.env through docker-bake.hcl, which stops if one is missing.
# Build the web server for staging and production HTTPS.
# Deployment supplies the static files from the application image.
ARG NGINX_VERSION
FROM nginx:${NGINX_VERSION}

# The official image's own start-up does the work: it renders /etc/nginx/templates/*.template into /etc/nginx/conf.d and starts Nginx in the foreground
# as PID 1. Only DOMAIN is substituted; docker-compose.prod.yml requires it. Certificates are published by scripts/renew-certificate.sh on the host.
ENV NGINX_ENVSUBST_FILTER=^DOMAIN$

# The fixed server configuration, and the part of it that depends on the environment.
COPY nginx/prod/nginx.conf /etc/nginx/nginx.conf
COPY nginx/prod/templates/default.conf.template /etc/nginx/templates/default.conf.template
# Copy the page Nginx serves itself while the application is unreachable, with the logo it shows: the application's own file, not a second copy kept in the repository.
COPY nginx/prod/maintenance.html /usr/share/nginx/maintenance/maintenance.html
COPY app/static/images/logo_bmh.png /usr/share/nginx/maintenance/logo_bmh.png

EXPOSE 80 443

# syntax=docker/dockerfile:1
#
# MediaFetch frontend image.
#
# Stage 1 builds the Vite bundle. Stage 2 serves the static files with nginx
# and reverse-proxies /api to the backend, so the browser only ever talks to a
# single origin (no CORS preflight, no credential juggling).

# ---------------------------------------------------------------- build stage
FROM node:22-alpine AS build

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

COPY tsconfig.json vite.config.ts index.html ./
COPY src ./src

# The app defaults to a relative "/api" base, which the nginx proxy below serves.
RUN npm run build

# -------------------------------------------------------------- runtime stage
FROM nginx:1.27-alpine AS runtime

# Used by /etc/nginx/templates/default.conf.template (substituted at startup).
ENV BACKEND_HOST=backend \
    BACKEND_PORT=8000

COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -q --spider http://127.0.0.1/ || exit 1

CMD ["nginx", "-g", "daemon off;"]

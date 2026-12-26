FROM node:26-alpine@sha256:6bd9ab43c0ec0190ca7b2d193906cb8b7edf6e7f4afa43ddeccd6452710bffb5 AS vendor

WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund
COPY scripts/vendor.js scripts/vendor.js
COPY src/role/brands.json src/role/brands.json
RUN node scripts/vendor.js

FROM nginx:alpine@sha256:7fc0fb4af7bf006aeb31aea88069976060f8f0a0a86b667126742cc17f4e31ae

RUN apk add --no-cache git python3

ENV MIG_GIT_PORT=8399 MIG_GIT_KEEP=3 MIG_GIT_REFRESH=900 MIG_ARTIFACT_GROUP=nginx

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY docker_entrypoint/05-mig-listen.sh /docker-entrypoint.d/05-mig-listen.sh
COPY docker_entrypoint/10-mig-github.sh /docker-entrypoint.d/10-mig-github.sh
COPY docker_entrypoint/20-mig-git.sh /docker-entrypoint.d/20-mig-git.sh
COPY mig/ /usr/local/lib/mig/
COPY src/ /usr/share/nginx/html/
COPY --from=vendor /build/src/vendor/ /usr/share/nginx/html/vendor/

RUN chmod +x /docker-entrypoint.d/05-mig-listen.sh \
      /docker-entrypoint.d/10-mig-github.sh /docker-entrypoint.d/20-mig-git.sh \
 && : > /etc/nginx/mig-listen.conf \
 && : > /etc/nginx/mig-github.conf \
 && : > /etc/nginx/mig-git.conf

EXPOSE 80

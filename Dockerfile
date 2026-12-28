FROM node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS vendor

WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund
COPY scripts/vendor.js scripts/vendor.js
COPY src/role/brands.json src/role/brands.json
RUN node scripts/vendor.js

FROM nginx:alpine@sha256:25a0ee122bb000ec1286aa01f6dd34c8e01fb1a2c730e723398c513093cdc2c8

RUN apk add --no-cache ca-certificates git python3 \
 && adduser -S -D -H -G nginx mig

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

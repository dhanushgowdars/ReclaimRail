FROM node:24-alpine AS build
WORKDIR /srv/reclaimrail/web
ENV NEXT_TELEMETRY_DISABLED=1
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build && npm prune --omit=dev --no-audit --no-fund

FROM node:24-alpine
WORKDIR /srv/reclaimrail/web
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1
COPY --from=build /srv/reclaimrail/web/package.json /srv/reclaimrail/web/next.config.ts ./
COPY --from=build /srv/reclaimrail/web/node_modules ./node_modules
COPY --from=build /srv/reclaimrail/web/public ./public
COPY --from=build --chown=node:node /srv/reclaimrail/web/.next ./.next
USER node
EXPOSE 3000
CMD ["node_modules/.bin/next", "start", "--hostname", "0.0.0.0", "--port", "3000"]

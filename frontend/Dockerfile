# Next.js frontend. NEXT_PUBLIC_API_BASE is baked in at BUILD time: it is the address the BROWSER uses to reach the
# gateway, so it must be reachable from the user's machine (default: the gateway port published on this computer).
FROM node:22-alpine AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
ARG NEXT_PUBLIC_API_BASE=http://127.0.0.1:8010
ENV NEXT_PUBLIC_API_BASE=$NEXT_PUBLIC_API_BASE \
    NEXT_TELEMETRY_DISABLED=1
RUN npm run build

FROM node:22-alpine
WORKDIR /web
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1
COPY --from=build /web/package.json /web/package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund && npm cache clean --force
COPY --from=build /web/.next ./.next
COPY --from=build /web/next.config.mjs ./next.config.mjs
RUN chown -R node:node /web
USER node
EXPOSE 3000
CMD ["npm", "run", "start"]

FROM node:24-slim AS build

ENV CI=true \
    npm_config_update_notifier=false

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

COPY index.html tsconfig.json tsconfig.app.json tsconfig.node.json vite.config.ts ./
COPY public ./public
COPY src ./src

RUN npm run build

FROM node:24-slim

ENV NODE_ENV=production \
    PORT=8080 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci --omit=dev && npm cache clean --force

COPY server ./server
COPY --from=build /app/dist ./dist

USER node

EXPOSE 8080

CMD ["node", "server/index.mjs"]

FROM node:22-alpine

WORKDIR /app
# Vite writes caches under /app, so the non-root user must own it.
RUN chown node:node /app
USER node

COPY --chown=node:node package.json package-lock.json ./
RUN npm ci

COPY --chown=node:node . .

EXPOSE 5173
# Dev server for local use.
CMD ["npm", "run", "dev"]

# syntax=docker/dockerfile:1.7

# Dev-mode container. For production, build the static bundle and serve
# via nginx (see README "Deploying" notes) — Vite's dev server is fine
# for local iteration and for the demo deployment.
FROM node:22-alpine

# Enable pnpm via corepack so we don't pin a specific npm-global install.
RUN corepack enable

WORKDIR /app

# Install deps first (cacheable layer).
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

# Copy source.
COPY . .

EXPOSE 5173

# --host 0.0.0.0 so requests from outside the container reach Vite.
CMD ["pnpm", "dev", "--host", "0.0.0.0", "--port", "5173"]

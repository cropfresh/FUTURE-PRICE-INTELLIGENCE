# CropFresh FPI dashboard — Next.js standalone build.
# Base pinned by tag; pin by digest when cutting a release.
FROM node:22-alpine AS builder

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM node:22-alpine

LABEL org.opencontainers.image.title="cropfresh-fpi-dashboard" \
      org.opencontainers.image.description="CropFresh price dashboard (FPI-003)"

RUN addgroup -S -g 10001 next && adduser -S -u 10001 -G next next
WORKDIR /app
COPY --from=builder --chown=10001:10001 /app/.next/standalone ./
COPY --from=builder --chown=10001:10001 /app/.next/static ./.next/static

USER 10001:10001
EXPOSE 3000
ENV HOSTNAME=0.0.0.0 PORT=3000

CMD ["node", "server.js"]

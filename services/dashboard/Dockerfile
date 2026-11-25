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

RUN addgroup -S next && adduser -S next -G next
WORKDIR /app
COPY --from=builder --chown=next:next /app/.next/standalone ./
COPY --from=builder --chown=next:next /app/.next/static ./.next/static

USER next
EXPOSE 3000
ENV HOSTNAME=0.0.0.0 PORT=3000

CMD ["node", "server.js"]

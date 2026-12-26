FROM node:24.22.3-bookworm-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM golang:1.27.5-bookworm AS server
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY cmd/ ./cmd/
COPY internal/ ./internal/
RUN CGO_ENABLED=0 go build -trimpath -o /server ./cmd/server

FROM debian:12.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -m 0700 -o 10001 -g 10001 /state \
    && touch /state/.volume-init && chown 10001:10001 /state/.volume-init
COPY --from=server /server /usr/local/bin/call-center
COPY --from=web /web/dist /srv/web
USER 10001:10001
ENTRYPOINT ["/usr/local/bin/call-center"]

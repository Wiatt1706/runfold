FROM golang:1.23-alpine AS builder
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY main.go admin.html ./
RUN CGO_ENABLED=0 GOOS=linux go build -mod=readonly -trimpath -ldflags="-s -w" -o /out/runfold-relay .

FROM alpine:3.21
RUN apk add --no-cache ca-certificates tzdata
COPY --from=builder /out/runfold-relay /usr/local/bin/runfold-relay
EXPOSE 18800
ENTRYPOINT ["/usr/local/bin/runfold-relay"]

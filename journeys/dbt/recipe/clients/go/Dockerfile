# A Starburst drivers toolchain image (client.toolchain_images): the Go client on trino-go-client v1.6.0, a
# static binary on distroless (non-root). Built by ../build-images.sh.
FROM golang:1.27@sha256:4e7a11d248b16260caa034237b6215aeafa85cb8014fd8617b09f3456fd332ad AS build
WORKDIR /src
COPY . .
RUN CGO_ENABLED=0 go build -o /out/client . && [ "$(/out/client --driver trino --version)" = "trino-go-client v1.6.0" ]

FROM gcr.io/distroless/static-debian12:nonroot@sha256:afa5c872c891853ca7fcf1f12c3edb23f7eeef36189728842dd51042ff57f7ab
COPY --from=build /out/client /client
USER 65532:65532
ENTRYPOINT ["/client", "--driver", "trino"]

# Qualification candidate for linux/arm64. No deployment configuration.
# Context must contain only rustfs extracted from the verified 1.0.7 musl ZIP.
FROM gcr.io/distroless/static-debian13@sha256:1bc76f0b74a48a40fc9856f2d412d6dded9c796c5bd36d7a3f4381f24b5f6bd3
LABEL org.opencontainers.image.source="https://github.com/rustfs/rustfs" \
      org.opencontainers.image.version="1.0.7" \
      org.opencontainers.image.revision="03c8a1733d57a6ffc3095f63f765d396f5d04a3a"
COPY --chown=65532:65532 --chmod=0555 rustfs /usr/bin/rustfs
USER 65532:65532
ENTRYPOINT ["/usr/bin/rustfs"]
CMD ["/data"]

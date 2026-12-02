# Appended to the release's deploy/Dockerfile. Reuse its actual Node/npm,
# Vite and Go embed/link stages; never build its s6 or Rust service stages.
FROM web AS localized-ui-tests
RUN npm test

# Named build context supplied as docker-image://ghcr.io/...@sha256:...
FROM rdpanel-official AS localized
COPY --from=panel --chmod=0755 /out/rdpanel /usr/bin/rdpanel

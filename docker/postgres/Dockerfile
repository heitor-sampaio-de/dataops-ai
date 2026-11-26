FROM postgres:17-alpine

# Apply Alpine security fixes available between official PostgreSQL image rebuilds.
RUN apk upgrade --no-cache libcrypto3 libssl3 libxml2

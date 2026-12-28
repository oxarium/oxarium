# The project's own code in the test of sandboxes (sandboxes.py), with the SDK as `npm pack` makes it. The server's certificate
# is one that nobody else knows, so the app is told whom to trust.
FROM node:24.24.0-alpine3.25@sha256:0b019592717d952c939500c73f855a8441f7b6d0b9ad4b4cdcaf086c7de477c4
WORKDIR /app
COPY sdk.tgz ./
RUN npm install --no-audit --no-fund ./sdk.tgz && rm sdk.tgz
COPY --chmod=0444 ca.pem app.mjs ./
ENV NODE_EXTRA_CA_CERTS=/app/ca.pem
USER node
CMD ["node", "app.mjs"]

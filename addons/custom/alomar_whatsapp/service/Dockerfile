FROM node:20-alpine

RUN apk add --no-cache git

WORKDIR /app
COPY package.json ./
RUN npm install --omit=dev
COPY server.js ./

VOLUME ["/data/sessions"]
EXPOSE 3000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD wget -qO- http://127.0.0.1:3000/health || exit 1

CMD ["node", "server.js"]

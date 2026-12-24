FROM node:22-alpine
WORKDIR /workspace/frontend
COPY package.json package-lock.json ./
RUN npm ci --registry=https://registry.npmjs.org --replace-registry-host=always --no-audit --no-fund --fetch-retries=2
COPY public public
COPY src src
COPY vite.config.ts evaluationPlugin.ts index.html tsconfig.json serve.mjs ./
CMD ["node", "serve.mjs"]

FROM node:24-alpine

WORKDIR /app

COPY package.json package-lock.json* ./
RUN npm install

COPY . .

EXPOSE 5173

# --host so the container is reachable from the Docker network.
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]

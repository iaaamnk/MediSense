FROM ghcr.io/cirruslabs/flutter:stable AS build

ARG API_BASE_URL=https://medisense-1-dnbo.onrender.com
WORKDIR /app

COPY pubspec.yaml analysis_options.yaml ./
COPY lib ./lib
COPY web ./web
COPY test ./test

RUN flutter create --platforms=web . \
    && flutter pub get \
    && flutter build web --release --dart-define=API_BASE_URL=${API_BASE_URL}

FROM nginx:alpine

ENV PORT=8080
COPY --from=build /app/build/web /usr/share/nginx/html
COPY nginx.conf.template /etc/nginx/templates/default.conf.template

EXPOSE 8080

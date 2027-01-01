ARG BUILDER_IMAGE
ARG BUILDER_VERSION
FROM ${BUILDER_IMAGE}:${BUILDER_VERSION} AS build

ARG BUILDER_SOURCE
ARG BUILDER_RELEASE
ARG BUILDER_CORE

RUN rm -rf /var/lib/apt/lists/* \
 && apt-get -o Acquire::Retries=3 update \
 && apt-get -o Acquire::Retries=3 install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
RUN python -m venv /opt/builder \
 && /opt/builder/bin/pip install --no-cache-dir --require-hashes --only-binary=:all: -r /tmp/requirements.txt

RUN git clone --quiet --depth 1 --branch "${BUILDER_RELEASE}" "${BUILDER_SOURCE}" /tmp/builder \
 && /opt/builder/bin/pip install --no-cache-dir --no-deps --no-build-isolation /tmp/builder

RUN XDG_CACHE_HOME=/tmp/cache /opt/builder/bin/infinito-builder new --core "${BUILDER_CORE}" --manifest /tmp/builder/infinito-builder.yml --target /tmp/role \
 && rm -rf "/tmp/cache/infinito-builder/core/${BUILDER_CORE}/.git" \
 && mv "/tmp/cache/infinito-builder/core/${BUILDER_CORE}" /opt/core

FROM ${BUILDER_IMAGE}:${BUILDER_VERSION}

COPY --from=build /opt/builder /opt/builder
COPY --from=build /opt/core /opt/core

ARG BUILDER_USER
ARG BUILDER_UID
ARG BUILDER_GID
RUN groupadd --system --gid "${BUILDER_GID}" "${BUILDER_USER}" \
 && useradd --system --uid "${BUILDER_UID}" --gid "${BUILDER_GID}" --no-create-home --shell /usr/sbin/nologin "${BUILDER_USER}"
USER ${BUILDER_UID}:${BUILDER_GID}

ENV INFINITO_BUILDER_CORE=/opt/core PYTHONDONTWRITEBYTECODE=1
CMD ["/opt/builder/bin/python", "-m", "infinito_builder.public"]

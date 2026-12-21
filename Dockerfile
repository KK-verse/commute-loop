# OSRM 26.11.0 Debian. Build the graph inside the image, outside Git.
FROM ghcr.io/project-osrm/osrm-backend@sha256:e1929ae2818226284d7ef007329098a30851c11528ab3712bc9c8d68da78278b AS base
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates python3-venv bash && rm -rf /var/lib/apt/lists/*

FROM base AS graph
WORKDIR /build
RUN apt-get update && apt-get install -y --no-install-recommends curl && python3 -m venv /tools && /tools/bin/pip install --no-cache-dir osmium==4.4.0
COPY routing/extract.py .
ARG MAP_BASE=https://download.openstreetmap.fr/extracts/asia/india
RUN set -eu; \
    curl --proto '=https' -fsSL --retry 3 "$MAP_BASE/uttar_pradesh.osm.pbf.md5" -o checksum; \
    curl --proto '=https' -fsSL --retry 3 "$MAP_BASE/uttar_pradesh.osm.pbf" -o uttar_pradesh.osm.pbf; \
    md5sum -c checksum; \
    mkdir /graph; \
    /tools/bin/python extract.py uttar_pradesh.osm.pbf /graph/noida.osm.pbf; \
    cd /graph; sha256sum noida.osm.pbf; \
    osrm-extract -t 1 -p /opt/car.lua noida.osm.pbf; \
    osrm-partition -t 1 noida.osrm; \
    osrm-customize -t 1 noida.osrm

FROM base
WORKDIR /srv
COPY backend/cloud-requirements.txt .
RUN python3 -m venv /venv && /venv/bin/pip install --no-cache-dir -r cloud-requirements.txt && /venv/bin/pip check
COPY --from=graph --chown=65534:65534 /graph/noida.osrm* /graph/
COPY backend/app backend/app
COPY db/postgis_extras.sql db/
COPY frontend frontend
COPY cloud/start.sh /srv/start.sh
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 APP_ENV=production CLOUD_DEMO=true ROUTING_URL=http://127.0.0.1:5005 ROUTING_PROVIDER=osrm
USER 65534:65534
RUN test -r /graph/noida.osrm.fileIndex && test -r /srv/backend/app/main.py
EXPOSE 10000
CMD ["bash", "/srv/start.sh"]

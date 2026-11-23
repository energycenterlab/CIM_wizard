# syntax=docker/dockerfile:1
# FME Form 2026.3, headless engine (`fme` CLI), on Ubuntu 24.04.
# eclab-cloud3 runs Ubuntu 20.04, which FME 2024.0+ no longer supports, so FME runs in this container.
# The .deb in ./installer is bind-mounted during the build, so it does not become an image layer.
FROM ubuntu:24.04

ARG FME_DEB=fme-form-2026.3_2026.3.0.0.26589~ubuntu.24.04_amd64.deb
# eclab-cloud3 cannot reach archive.ubuntu.com or security.ubuntu.com; this mirror works (Nov 2026)
ARG APT_MIRROR=http://it.archive.ubuntu.com/ubuntu/

ENV DEBIAN_FRONTEND=noninteractive
RUN sed -i "s#http://archive.ubuntu.com/ubuntu/#${APT_MIRROR}#g; s#http://security.ubuntu.com/ubuntu/#${APT_MIRROR}#g" \
        /etc/apt/sources.list.d/ubuntu.sources

RUN --mount=type=bind,source=installer,target=/installer \
    apt-get update \
 && apt-get install -y --no-install-recommends "/installer/${FME_DEB}" \
 && rm -rf /var/lib/apt/lists/* \
 # the machine id is mounted from ./state/machine at run time (see docker-compose.yml)
 && rm -f /usr/share/FME/Licenses/fme.uuid

ENV FME_HOME=/opt/fme-form-2026.3/ \
    PATH=/opt/fme-form-2026.3:$PATH \
    FME_TEMP=/work/tmp

WORKDIR /work
ENTRYPOINT ["fme"]
